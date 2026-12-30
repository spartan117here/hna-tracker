import type {
  SectionBColumnRoles,
  WorksheetSectionBAnalytics,
  WorksheetSectionBColumn,
  WorksheetSectionBRow,
} from "../types/api";

const NEGATIVE_DATE_VALUES = new Set([
  "no",
  "n",
  "nil",
  "none",
  "n/a",
  "na",
  "-",
  "--",
  "not invited",
  "not attending",
  "declined",
  "cancelled",
  "canceled",
  "0",
  "false",
]);

export function resolveSectionBColumnRoles(
  columns: WorksheetSectionBColumn[],
  backendRoles?: SectionBColumnRoles
): Required<SectionBColumnRoles> {
  const resolved: Required<SectionBColumnRoles> = {
    cust_id: backendRoles?.cust_id ?? null,
    customer_name: backendRoles?.customer_name ?? null,
    mobile_number: backendRoles?.mobile_number ?? null,
    customer_category: backendRoles?.customer_category ?? null,
    source: backendRoles?.source ?? null,
    inviter_name: backendRoles?.inviter_name ?? null,
    gold_weight: backendRoles?.gold_weight ?? null,
    diamond_cts: backendRoles?.diamond_cts ?? null,
    silver_weight: backendRoles?.silver_weight ?? null,
    feb6: backendRoles?.feb6 ?? null,
    feb6_session: backendRoles?.feb6_session ?? null,
    feb7: backendRoles?.feb7 ?? null,
    feb7_session: backendRoles?.feb7_session ?? null,
  };

  let lastDateRole: "feb6" | "feb7" | null = null;
  const sorted = [...columns].sort((a, b) => a.column_index - b.column_index);

  for (const col of sorted) {
    const ltr = col.column_letter;
    const hdr = col.header.toLowerCase().replace(/\s+/g, " ").trim();

    if (!resolved.cust_id && (hdr.includes("cust id") || hdr.includes("customer id") || hdr.includes("client code") || hdr === "id")) {
      resolved.cust_id = ltr;
    } else if (
      !resolved.inviter_name &&
      (hdr.includes("invite person") || hdr.includes("invited by") || hdr.includes("inviter") || hdr.includes("staff") || hdr.includes("employee"))
    ) {
      resolved.inviter_name = ltr;
    } else if (
      !resolved.customer_name &&
      (hdr.includes("customers name") || hdr.includes("customer name") || hdr.includes("guest full name") || hdr.includes("guest name") || hdr.includes("name"))
    ) {
      resolved.customer_name = ltr;
    } else if (!resolved.mobile_number && (hdr.includes("mobile") || hdr.includes("phone") || hdr.includes("contact"))) {
      resolved.mobile_number = ltr;
    } else if (!resolved.customer_category && (hdr.includes("category") || hdr.includes("segment") || hdr.includes("tier"))) {
      resolved.customer_category = ltr;
    } else if (!resolved.source && (hdr === "source" || hdr === "branch" || hdr === "source / branch")) {
      resolved.source = ltr;
    } else if (!resolved.gold_weight && hdr.includes("gold")) {
      resolved.gold_weight = ltr;
    } else if (!resolved.diamond_cts && hdr.includes("diamond")) {
      resolved.diamond_cts = ltr;
    } else if (!resolved.silver_weight && hdr.includes("silver")) {
      resolved.silver_weight = ltr;
    } else if (hdr.includes("m/a/e") || hdr.includes("morning/afternoon/evening") || hdr.includes("session") || hdr.includes("slot")) {
      if (hdr.includes("feb 6") || hdr.includes("feb6") || hdr.includes("day 1")) {
        resolved.feb6_session = resolved.feb6_session || ltr;
      } else if (hdr.includes("feb 7") || hdr.includes("feb7") || hdr.includes("day 2")) {
        resolved.feb7_session = resolved.feb7_session || ltr;
      } else if (lastDateRole === "feb6" && !resolved.feb6_session) {
        resolved.feb6_session = ltr;
      } else if (lastDateRole === "feb7" && !resolved.feb7_session) {
        resolved.feb7_session = ltr;
      } else if (!resolved.feb6_session) {
        resolved.feb6_session = ltr;
      } else if (!resolved.feb7_session) {
        resolved.feb7_session = ltr;
      }
    } else if (hdr.includes("feb 6") || hdr.includes("feb6") || hdr.includes("february 6") || hdr.includes("day 1")) {
      resolved.feb6 = resolved.feb6 || ltr;
      lastDateRole = "feb6";
    } else if (hdr.includes("feb 7") || hdr.includes("feb7") || hdr.includes("february 7") || hdr.includes("day 2")) {
      resolved.feb7 = resolved.feb7 || ltr;
      lastDateRole = "feb7";
    }
  }

  return resolved;
}

export function getRowCellText(row: WorksheetSectionBRow, colLetter: string | null | undefined): string {
  if (!colLetter) return "";
  const cell = row.cells?.[colLetter];
  const raw = cell?.display_value ?? cell?.value;
  if (raw === null || raw === undefined) return "";
  return String(raw).trim();
}

export function getRowCellNumber(row: WorksheetSectionBRow, colLetter: string | null | undefined): number {
  if (!colLetter) return 0;
  const cell = row.cells?.[colLetter];
  const raw = cell?.value ?? cell?.display_value;
  if (raw === null || raw === undefined) return 0;
  const cleaned = String(raw).replace(/[,\s]/g, "");
  if (!cleaned) return 0;
  const parsed = Number(cleaned);
  return Number.isFinite(parsed) ? parsed : 0;
}

export function formatWeight(val: number, suffix: string): string {
  const formatted = val.toLocaleString("en-IN", { maximumFractionDigits: 3 });
  return `${formatted} ${suffix}`.trim();
}

export function formatSessionLabel(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "";
  const low = trimmed.toLowerCase();
  if (low === "m" || low === "morning" || low === "morn" || low === "am") return "Morning";
  if (low === "a" || low === "afternoon" || low === "aft" || low === "noon" || low === "pm") return "Afternoon";
  if (low === "e" || low === "evening" || low === "eve") return "Evening";
  return trimmed;
}

function normalizeSessionTuple(raw: string): { key: string; label: string } | null {
  const label = formatSessionLabel(raw);
  if (!label) return null;
  const low = label.toLowerCase();
  if (["-", "--", "na", "n/a", "nil", "none"].includes(low)) return null;
  if (label === "Morning") return { key: "M", label: "Morning" };
  if (label === "Afternoon") return { key: "A", label: "Afternoon" };
  if (label === "Evening") return { key: "E", label: "Evening" };
  return { key: label.toUpperCase(), label };
}

function isActiveDateEntry(dateText: string, sessionText: string): boolean {
  if (normalizeSessionTuple(sessionText)) return true;
  const clean = dateText.trim().toLowerCase();
  if (!clean) return false;
  return !NEGATIVE_DATE_VALUES.has(clean);
}

export function deriveFallbackAnalytics(
  rows: WorksheetSectionBRow[],
  roles: Required<SectionBColumnRoles>
): WorksheetSectionBAnalytics {
  let gold = 0;
  let diamond = 0;
  let silver = 0;
  let feb6Count = 0;
  let feb7Count = 0;

  const catMap = new Map<string, { key: string; label: string; count: number; gold_weight: number; diamond_cts: number; silver_weight: number }>();
  const srcMap = new Map<string, { key: string; label: string; count: number; gold_weight: number; diamond_cts: number; silver_weight: number }>();
  const sessMap = new Map<string, { key: string; label: string; feb6_count: number; feb7_count: number; total_count: number }>([
    ["M", { key: "M", label: "Morning", feb6_count: 0, feb7_count: 0, total_count: 0 }],
    ["A", { key: "A", label: "Afternoon", feb6_count: 0, feb7_count: 0, total_count: 0 }],
    ["E", { key: "E", label: "Evening", feb6_count: 0, feb7_count: 0, total_count: 0 }],
  ]);

  for (const row of rows) {
    const g = getRowCellNumber(row, roles.gold_weight);
    const d = getRowCellNumber(row, roles.diamond_cts);
    const s = getRowCellNumber(row, roles.silver_weight);
    gold += g;
    diamond += d;
    silver += s;

    const catRaw = getRowCellText(row, roles.customer_category);
    const catLabel = catRaw || "Uncategorized";
    const catKey = catRaw ? catRaw.toLowerCase() : "__uncategorized__";
    const cb = catMap.get(catKey) || { key: catKey, label: catLabel, count: 0, gold_weight: 0, diamond_cts: 0, silver_weight: 0 };
    cb.count += 1;
    cb.gold_weight = Number((cb.gold_weight + g).toFixed(3));
    cb.diamond_cts = Number((cb.diamond_cts + d).toFixed(3));
    cb.silver_weight = Number((cb.silver_weight + s).toFixed(3));
    catMap.set(catKey, cb);

    const srcRaw = getRowCellText(row, roles.source);
    const srcLabel = srcRaw || "Unspecified";
    const srcKey = srcRaw ? srcRaw.toLowerCase() : "__unspecified__";
    const sb = srcMap.get(srcKey) || { key: srcKey, label: srcLabel, count: 0, gold_weight: 0, diamond_cts: 0, silver_weight: 0 };
    sb.count += 1;
    sb.gold_weight = Number((sb.gold_weight + g).toFixed(3));
    sb.diamond_cts = Number((sb.diamond_cts + d).toFixed(3));
    sb.silver_weight = Number((sb.silver_weight + s).toFixed(3));
    srcMap.set(srcKey, sb);

    const f6Text = getRowCellText(row, roles.feb6);
    const f6SessText = getRowCellText(row, roles.feb6_session);
    const f6Sess = normalizeSessionTuple(f6SessText);
    if (isActiveDateEntry(f6Text, f6SessText)) feb6Count += 1;
    if (f6Sess) {
      const entry = sessMap.get(f6Sess.key) || { key: f6Sess.key, label: f6Sess.label, feb6_count: 0, feb7_count: 0, total_count: 0 };
      entry.feb6_count += 1;
      entry.total_count += 1;
      sessMap.set(f6Sess.key, entry);
    }

    const f7Text = getRowCellText(row, roles.feb7);
    const f7SessText = getRowCellText(row, roles.feb7_session);
    const f7Sess = normalizeSessionTuple(f7SessText);
    if (isActiveDateEntry(f7Text, f7SessText)) feb7Count += 1;
    if (f7Sess) {
      const entry = sessMap.get(f7Sess.key) || { key: f7Sess.key, label: f7Sess.label, feb6_count: 0, feb7_count: 0, total_count: 0 };
      entry.feb7_count += 1;
      entry.total_count += 1;
      sessMap.set(f7Sess.key, entry);
    }
  }

  const sortBuckets = <T extends { count: number; label: string }>(arr: T[]) =>
    arr.sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));

  const sessList = rows.length === 0 ? [] : Array.from(sessMap.values());

  return {
    total_customers: rows.length,
    total_gold_weight: Number(gold.toFixed(3)),
    total_diamond_cts: Number(diamond.toFixed(3)),
    total_silver_weight: Number(silver.toFixed(3)),
    feb6_count: feb6Count,
    feb7_count: feb7Count,
    category_distribution: sortBuckets(Array.from(catMap.values())),
    source_distribution: sortBuckets(Array.from(srcMap.values())),
    date_distribution:
      rows.length === 0
        ? []
        : [
            {
              key: "feb6",
              label: "Feb 6th",
              count: feb6Count,
              sessions: sessList.filter((s) => s.feb6_count > 0 || ["M", "A", "E"].includes(s.key)).map((s) => ({
                key: s.key,
                label: s.label,
                count: s.feb6_count,
              })),
            },
            {
              key: "feb7",
              label: "Feb 7th",
              count: feb7Count,
              sessions: sessList.filter((s) => s.feb7_count > 0 || ["M", "A", "E"].includes(s.key)).map((s) => ({
                key: s.key,
                label: s.label,
                count: s.feb7_count,
              })),
            },
          ],
    session_distribution: sessList,
  };
}
