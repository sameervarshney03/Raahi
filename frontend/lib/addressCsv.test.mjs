import test from "node:test";
import assert from "node:assert/strict";
import { updateEntrancePinCsv } from "./addressCsv.ts";
import { parseCsvPreviewRows } from "./csvPreview.ts";

const sample = 'order_id,entrance_id,lat,lon,address_complete,preferred_slot\r\nA1,E1,12,77,0,"morning, after 10"\r\nA2,E1,12,77,0,unknown\r\nA3,E2,12.00002,77,1,unknown\r\n';

test("pin correction updates only the selected entrance and keeps quoted cells", () => {
  const changed = parseCsvPreviewRows(updateEntrancePinCsv(sample, "A1", 12.5, 77.5, true));
  assert.equal(changed.error, null);
  assert.deepEqual(changed.rows.map((row) => row.slice(1, 5)), [
    ["E1", "12.5", "77.5", "1"], ["E1", "12.5", "77.5", "0"], ["E2", "12.00002", "77", "1"],
  ]);
  assert.equal(changed.rows[0][5], "morning, after 10");
});

test("pin correction rejects placeholders, duplicate orders and malformed rows", () => {
  assert.throws(() => updateEntrancePinCsv(sample, "A1", 0, 0, false), /near 0,0/);
  assert.throws(() => updateEntrancePinCsv(sample, "A1", 91, 77, false), /WGS84/);
  assert.throws(() => updateEntrancePinCsv(sample, "missing", 12, 77, false), /unique order ID/);
  assert.throws(() => updateEntrancePinCsv(sample + "A4,E2\r\n", "A1", 12, 77, false), /row lengths/);
});

test("changing an entrance ID moves only the selected order", () => {
  const changed = parseCsvPreviewRows(updateEntrancePinCsv(sample, "A1", 12.5, 77.5, false, "E4"));
  assert.deepEqual(changed.rows.map((row) => row.slice(1, 4)), [
    ["E4", "12.5", "77.5"], ["E1", "12", "77"], ["E2", "12.00002", "77"],
  ]);
  assert.throws(() => updateEntrancePinCsv(sample, "A1", 12.5, 77.5, false, "Flat 4, John"), /anonymised entrance ID/);
});

test("address references and postal PIN update only the selected order", () => {
  const changed = parseCsvPreviewRows(updateEntrancePinCsv(sample, "A1", 12.5, 77.5, false, "E1", {
    postal_code: "560102", building_ref: "BLDG_7", floor_ref: "F3", landmark_ref: "LANDMARK_2",
  }));
  assert.equal(changed.error, null);
  const index = Object.fromEntries(changed.headers.map((name, column) => [name, column]));
  assert.deepEqual(changed.rows.map((row) => row[index.postal_code]), ["560102", "", ""]);
  assert.deepEqual(changed.rows.map((row) => row[index.building_ref]), ["BLDG_7", "", ""]);
  assert.deepEqual(changed.rows.map((row) => row[index.floor_ref]), ["F3", "", ""]);
  assert.deepEqual(changed.rows.map((row) => row[index.landmark_ref]), ["LANDMARK_2", "", ""]);
  assert.throws(() => updateEntrancePinCsv(sample, "A1", 12, 77, false, "E1", {
    postal_code: "056010",
  }), /postal_code/);
  assert.throws(() => updateEntrancePinCsv(sample, "A1", 12, 77, false, "E1", {
    building_ref: "someone@example.com",
  }), /pseudonymous code/);
});

import { pinFile, readPins, matchPin } from "./addressCsv.ts";

test("saved pins omit order data and only suggest unambiguous matches", () => {
  const row = { entrance_id:"E1", postal_code:"560102", building_ref:"B1", lat:12.5, lon:77.5 };
  const pins = readPins(pinFile([{...row, order_id:"private", floor_ref:"F1"}]));
  assert.deepEqual(pins, [row]);
  const current = [{...row, lat:12}];
  assert.equal(matchPin(pins, current, "E1").lat, 12.5);
  assert.equal(current[0].lat, 12);
  assert.equal(matchPin(pins, current, "E01"), null);
  assert.equal(matchPin([...pins,...current], current, "E1"), null);
  for (const field of ["postal_code","building_ref"]) {
    assert.equal(matchPin(pins, [...current,{...row,[field]:""}], "E1"), null);
  }
  for (const lat of [null, "12", 91]) assert.throws(() => readPins(pinFile([{...row,lat}])));
  assert.throws(() => readPins(pinFile([{...row,lat:0,lon:0}])));
});
