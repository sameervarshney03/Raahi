/** Browser-side display preview. The server remains authoritative for validation. */
export function parseCsvPreviewRows(text: string): {
  headers: string[];
  rows: string[][];
  error: string | null;
} {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let inQuotes = false;
  const clean = text.replace(/^\uFEFF/, "");

  if (clean.includes("\0")) {
    return { headers: [], rows: [], error: "CSV contains binary NUL bytes. Export a UTF-8 text CSV." };
  }

  for (let i = 0; i < clean.length; i++) {
    const ch = clean[i];
    if (inQuotes) {
      if (ch === '"' && clean[i + 1] === '"') {
        cell += '"';
        i++;
      } else if (ch === '"') {
        inQuotes = false;
      } else {
        cell += ch;
      }
    } else if (ch === '"' && cell === "") {
      inQuotes = true;
    } else if (ch === ",") {
      row.push(cell.trim());
      cell = "";
    } else if (ch === "\r" || ch === "\n") {
      if (ch === "\r" && clean[i + 1] === "\n") i++;
      row.push(cell.trim());
      cell = "";
      if (row.some((value) => value.length > 0)) rows.push(row);
      row = [];
    } else {
      cell += ch;
    }
  }

  if (inQuotes) {
    return { headers: [], rows: [], error: "CSV has an unterminated quoted field. Export it again with balanced quotes." };
  }
  if (cell.length > 0 || row.length > 0) {
    row.push(cell.trim());
    if (row.some((value) => value.length > 0)) rows.push(row);
  }
  return { headers: rows[0] ?? [], rows: rows.slice(1), error: null };
}
