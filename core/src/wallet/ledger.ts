// The persistent spend ledger (OpenHuman's web3::wallet::ledger).
//
// Every execute writes one record BEFORE anything is signed (`pending`) and
// updates it afterwards (`broadcast` with the signature, or `in_doubt` with
// the error). A refused execute is recorded `refused` for the audit trail.
// The spend policy sums these records for its rolling caps, so a crash
// between the two writes leaves a `pending` record that still counts.
//
// Records are one JSON file (mode 0600), rewritten atomically; reserve() holds
// an in-process mutex and a cross-process lock file across read, decide and
// write, so two cores cannot both pass the same cap.
import { join } from "node:path";
import { readJsonFile, withFileLock, withMutex, writeFileAtomic } from "./util.js";

export type LedgerStatus = "pending" | "broadcast" | "in_doubt" | "refused";
export type LedgerKind = "transfer" | "program" | "swap" | "bridge" | "dapp";

export interface LedgerRecord {
  id: string;
  quoteId: string;
  createdAtMs: number;
  updatedAtMs: number;
  origin: string;
  originClass: string;
  policyApplied: boolean;
  chain: string;
  evmNetwork?: string;
  assetSymbol: string;
  tokenAddress?: string;
  toAddress: string;
  amountRaw: string;
  status: LedgerStatus;
  transactionHash?: string;
  error?: string;
  /** Absent for a transfer. */
  kind?: LedgerKind;
  /** Absent for the primary account. */
  accountIndex?: number;
}

export function countsAgainstCaps(status: LedgerStatus): boolean {
  return status !== "refused";
}

/** The amount as an integer; an unparseable amount reads as huge so it can only make a cap stricter. */
export function recordAmount(record: LedgerRecord): bigint {
  return /^\s*\d+\s*$/.test(record.amountRaw) ? BigInt(record.amountRaw.trim()) : (1n << 128n) - 1n;
}

const STATUSES: readonly string[] = ["pending", "broadcast", "in_doubt", "refused"];
const KINDS: readonly string[] = ["transfer", "program", "swap", "bridge", "dapp"];

/**
 * Whether a stored value has the shape every writer here writes. The caps read
 * these fields by comparison -- a record missing `createdAtMs` falls out of
 * every rolling window, one with a mistyped `kind` or `accountIndex` is not
 * the transfer the cap counts -- so a damaged record read as history would let
 * a cap forget what was spent, the same reason a missing records list throws.
 * Unknown extra fields are kept: a newer writer may add one.
 */
function isLedgerRecord(r: unknown): r is LedgerRecord {
  if (typeof r !== "object" || r === null || Array.isArray(r)) return false;
  const o = r as Record<string, unknown>;
  const str = (k: string) => typeof o[k] === "string";
  const optStr = (k: string) => o[k] === undefined || str(k);
  const ms = (k: string) => typeof o[k] === "number" && Number.isFinite(o[k]);
  return (
    ["id", "quoteId", "origin", "originClass", "chain", "assetSymbol", "toAddress", "amountRaw"].every(str) &&
    ms("createdAtMs") && ms("updatedAtMs") &&
    typeof o.policyApplied === "boolean" &&
    STATUSES.includes(o.status as string) &&
    (o.kind === undefined || KINDS.includes(o.kind as string)) &&
    (o.accountIndex === undefined || (Number.isInteger(o.accountIndex) && (o.accountIndex as number) >= 0)) &&
    ["evmNetwork", "tokenAddress", "transactionHash", "error"].every(optStr)
  );
}

export class SpendLedger {
  private readonly file: string;

  constructor(dir: string) {
    this.file = join(dir, "spend-ledger.json");
  }

  records(): LedgerRecord[] {
    const doc = readJsonFile<{ records?: unknown }>(this.file);
    if (!doc) return [];
    if (!Array.isArray(doc.records)) throw new Error("spend-ledger.json has no records list; restore it before the wallet can spend");
    if (!doc.records.every(isLedgerRecord)) {
      throw new Error("spend-ledger.json holds a record that is not a ledger record; restore it before the wallet can spend");
    }
    return doc.records;
  }

  /** The newest LIMIT records, newest first. */
  recent(limit: number): LedgerRecord[] {
    return this.records().slice().reverse().slice(0, limit);
  }

  private write(records: LedgerRecord[]): void {
    writeFileAtomic(this.file, JSON.stringify({ records }, null, 1));
  }

  /** Insert or replace RECORD (by id). */
  async put(record: LedgerRecord): Promise<void> {
    // A writer must never commit a record records() would refuse: a
    // malformed broadcast hash from an RPC node would otherwise turn one
    // bad response into a ledger no later read or reservation can open.
    if (!isLedgerRecord(record)) {
      throw new Error("refusing to write a record that is not a ledger record");
    }
    await this.locked(() => {
      const all = this.records();
      const at = all.findIndex((r) => r.id === record.id);
      if (at >= 0) all[at] = record;
      else all.push(record);
      all.sort((a, b) => a.createdAtMs - b.createdAtMs);
      this.write(all);
    });
  }

  /**
   * Decide and reserve as one step. DECIDE sees every record and returns the
   * `pending` record to reserve, or throws to refuse. Nothing may be signed
   * before this returns.
   */
  async reserve(decide: (records: LedgerRecord[]) => LedgerRecord): Promise<LedgerRecord> {
    return this.locked(() => {
      const all = this.records();
      const record = decide(all);
      if (!isLedgerRecord(record)) {
        throw new Error("refusing to reserve a record that is not a ledger record");
      }
      all.push(record);
      all.sort((a, b) => a.createdAtMs - b.createdAtMs);
      this.write(all);
      return record;
    });
  }

  private locked<T>(body: () => T): Promise<T> {
    return withMutex(this.file, () => withFileLock(this.file, body));
  }
}

/**
 * Marks RECORD `broadcast` with HASH after the transaction went out. The transaction is already on its way, so a
 * failed write is retried once and then reported (false), never thrown: the caller must still hand the hash back,
 * and must not send again. The record stays `pending`, which keeps counting against the caps.
 */
export async function recordBroadcast(ledger: SpendLedger, record: LedgerRecord, hash: string, updatedAtMs: number): Promise<boolean> {
  // The hash comes from a configured RPC node, whose result adapters may
  // hand through untyped: persisting a non-string hash would write a
  // record records() then refuses, bricking the shared ledger. Keep the
  // reserved record pending instead -- it still counts against the caps,
  // so the spend stays accounted for without unvalidated metadata.
  if (typeof hash !== "string" || hash.length === 0 || !Number.isFinite(updatedAtMs)) return false;
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      await ledger.put({ ...record, status: "broadcast", transactionHash: hash, updatedAtMs });
      return true;
    } catch {
      /* try once more */
    }
  }
  return false;
}
