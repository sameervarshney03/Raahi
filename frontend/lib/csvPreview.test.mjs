import test from "node:test";
import assert from "node:assert/strict";
import { parseCsvPreviewRows } from "./csvPreview.ts";

test("preview counts logical records with quoted commas and line breaks", () => {
  const result = parseCsvPreviewRows('order_id,entrance_id\r\nA1,"Gate, East"\r\nA2,"Gate\nWest"\r\n');
  assert.equal(result.error, null);
  assert.deepEqual(result.headers, ["order_id", "entrance_id"]);
  assert.deepEqual(result.rows, [["A1", "Gate, East"], ["A2", "Gate\nWest"]]);
});

test("preview blocks unterminated quotes and binary NUL", () => {
  assert.match(parseCsvPreviewRows('order_id\n"unfinished\n').error, /unterminated quoted field/);
  assert.match(parseCsvPreviewRows('order_id\nA1\0').error, /binary NUL/);
});

test("quote inside an unquoted cell does not start a multiline field", () => {
  const result = parseCsvPreviewRows('order_id,entrance_id\nA1,Gate"East\n');
  assert.equal(result.error, null);
  assert.deepEqual(result.rows, [["A1", 'Gate"East']]);
});
