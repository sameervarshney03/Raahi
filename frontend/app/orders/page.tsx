"use client";

import React, { useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useQuery } from "@tanstack/react-query";
import {
  Upload,
  Download,
  Search,
  AlertCircle,
  CheckCircle2,
  RotateCcw,
  FileSpreadsheet,
  ShieldAlert,
  X,
} from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { parseCsvPreviewRows } from "@/lib/csvPreview";
import { matchPin, pinFile, readPins, updateEntrancePinCsv } from "@/lib/addressCsv";
import { useAmazonEvidence, useHealth, useRefreshBatchRaahi } from "@/hooks/useRaahi";
import type { AddressReview, CsvValidationSummary, DataQualityReport, OrderItem } from "@/types/raahi";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/primitives";

const MAX_CSV_BYTES = 2 * 1024 * 1024;
const MAX_CSV_ORDERS = 200;
const cartoMapConfigured = Boolean(process.env.NEXT_PUBLIC_CARTO_API_KEY?.trim());
const AddressPinMap = dynamic(
  () => import("@/components/AddressPinMap").then((module) => module.AddressPinMap),
  { ssr: false },
);

interface StagedCsvPreview {
  file: File;
  headers: string[];
  previewRows: string[][];
  totalOrders: number;
  clientWarning: string | null;
  clientError: string | null;
}

function addressReviewFailure(error: unknown): string {
  if (error instanceof ApiError && error.payload && typeof error.payload === "object") {
    const payload = (error.payload as { detail?: unknown }).detail;
    if (payload && typeof payload === "object") {
      const detail = payload as { detail?: string; errors?: Array<{
        row_number: number | null; column: string; cause: string; remedy: string;
      }> };
      const issues = detail.errors?.slice(0, 5).map((item) =>
        `Row ${item.row_number ?? "file"}, ${item.column}: ${item.cause} ${item.remedy}`
      ) ?? [];
      return [detail.detail, ...issues].filter(Boolean).join(" ") || error.message;
    }
  }
  return error instanceof Error ? error.message : "Address review failed.";
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function AddressScores({ report }: { report: AddressReview }) {
  const [message, setMessage] = useState("");
  if (!report.items.every(row => row.deductions && row.missing_details && row.possible_duplicate_ids)) {
    return <p>Address scores require the updated Raahi API. The existing pin review is still available.</p>;
  }
  function download() {
    try {
      const text = pinFile(report.items);
      readPins(text);
      const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = "raahi-pins.json";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setMessage("Keep this file private. It contains entrance coordinates and references.");
    } catch {
      setMessage("Correct placeholder coordinates before saving pins.");
    }
  }
  return <div className="space-y-2 border-t border-amber-200 py-2">
    <details>
      <summary className="cursor-pointer font-semibold">Address scores for all {report.total_orders} orders</summary>
      <p className="my-2">Completeness counts four fields equally, including optional references. Confidence starts at 100 and subtracts the warnings shown below. Neither score verifies a location or predicts delivery success.</p>
      <ol className="max-h-60 overflow-auto divide-y divide-amber-200">
        {[...report.items].sort((a,b) => a.confidence_score - b.confidence_score).map(row =>
          <li key={row.order_id} className="py-2">
            <strong>{row.order_id} / {row.entrance_id}</strong> · Completeness {row.completeness_score}/100 · Confidence {row.confidence_score}/100
            {row.missing_details.length > 0 && <p>Missing: {row.missing_details.join(", ")}</p>}
            <p>{Object.entries(row.deductions).map(([name, value]) => name + " (-" + value + ")").join(" · ") || "No conflicts detected. Pin unverified."}</p>
            {row.possible_duplicate_ids.length > 0 && <p>Check possible duplicate: {row.possible_duplicate_ids.join(", ")}</p>}
          </li>)}
      </ol>
    </details>
    <button type="button" className="underline font-medium" onClick={download}>Save entrance pins to this device</button>
    <p>Save after reviewing corrections. The file includes precise coordinates, entrance IDs, PINs and building references. Keep it private.</p>
    {message && <p role="status">{message}</p>}
  </div>;
}

export default function OrdersPage() {
  const {data: health} = useHealth();
  return <OrdersForBatch key={health?.active_batch_id ?? "loading"} />;
}

function OrdersForBatch() {
  const [search, setSearch] = useState("");
  const [payment, setPayment] = useState("all");
  const [addressType, setAddressType] = useState("all");
  const [highRiskOnly, setHighRiskOnly] = useState(false);
  const [page, setPage] = useState(1);
  const [selectedOrder, setSelectedOrder] = useState<OrderItem | null>(null);
  const [uploadErrors, setUploadErrors] = useState<
    Array<{ row_number: number | null; column: string; cause: string; remedy: string }>
  >([]);
  const [uploadSuccess, setUploadSuccess] = useState<string>("");
  const [dataQuality, setDataQuality] = useState<DataQualityReport | null>(null);
  const [validationSummary, setValidationSummary] = useState<CsvValidationSummary | null>(null);
  const [riderValidation, setRiderValidation] = useState<{
    detail: string; summary: CsvValidationSummary | null; errors: string[]; ok: boolean;
  } | null>(null);
  const [validatingRiders, setValidatingRiders] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [stagedCsv, setStagedCsv] = useState<StagedCsvPreview | null>(null);
  const [addressReview, setAddressReview] = useState<AddressReview | null>(null);
  const [addressReviewBatchId, setAddressReviewBatchId] = useState<string | null>(null);
  const [reviewingAddresses, setReviewingAddresses] = useState(false);
  const [addressReviewError, setAddressReviewError] = useState("");
  const [addressAcknowledged, setAddressAcknowledged] = useState(false);
  const [correctionOrderId, setCorrectionOrderId] = useState("");
  const [correctionEntranceId, setCorrectionEntranceId] = useState("");
  const [correctionLat, setCorrectionLat] = useState("");
  const [correctionLon, setCorrectionLon] = useState("");
  const [correctionPostalCode, setCorrectionPostalCode] = useState("");
  const [correctionBuildingRef, setCorrectionBuildingRef] = useState("");
  const [correctionFloorRef, setCorrectionFloorRef] = useState("");
  const [correctionLandmarkRef, setCorrectionLandmarkRef] = useState("");
  const [confirmDetails, setConfirmDetails] = useState(false);
  const [correctionError, setCorrectionError] = useState("");
  const [applyingPin, setApplyingPin] = useState(false);
  const [showPinMap, setShowPinMap] = useState(false);
  const reviewGeneration = useRef(0);
  const correctionFormRef = useRef<HTMLDivElement | null>(null);
  const [confirmingReset, setConfirmingReset] = useState(false);
  const [resettingDemo, setResettingDemo] = useState(false);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const refreshBatch = useRefreshBatchRaahi();
  const health = useHealth();
  const {data: evidence} = useAmazonEvidence();
  const screening = evidence?.batch_id === health.data?.active_batch_id ? evidence?.screening : null;
  const scores = new Map(screening?.rows.map(row => [row.order_id, row]) ?? []);

  const uploadsAllowed = health.data?.csv_uploads_allowed ?? false;
  const isCustomDataset = health.data?.dataset_kind === "custom";
  const activeAddressReview = useQuery({
    queryKey: ["address-review", health.data?.active_batch_id],
    queryFn: api.activeAddressReview,
    enabled: isCustomDataset && health.data?.status === "ok",
  });
  const [savedPins, setSavedPins] = useState<ReturnType<typeof readPins>>([]);
  const [pinFileError, setPinFileError] = useState("");
  const selectedPin = addressReview?.items.find(row => row.order_id === correctionOrderId);
  const suggestion = selectedPin && addressReview && selectedPin.entrance_id === correctionEntranceId &&
    selectedPin.building_ref === correctionBuildingRef && selectedPin.postal_code === correctionPostalCode
    ? matchPin(savedPins, addressReview.items, selectedPin.entrance_id) : null;
  const selectCorrectionOrder = (orderId: string, scroll = false) => {
    const item = addressReview?.items.find((entry) => entry.order_id === orderId);
    setCorrectionOrderId(orderId);
    setCorrectionEntranceId(item?.entrance_id ?? "");
    setCorrectionLat(item ? String(item.lat) : "");
    setCorrectionLon(item ? String(item.lon) : "");
    setCorrectionPostalCode(item?.postal_code ?? "");
    setCorrectionBuildingRef(item?.building_ref ?? "");
    setCorrectionFloorRef(item?.floor_ref ?? "");
    setCorrectionLandmarkRef(item?.landmark_ref ?? "");
    setConfirmDetails(false);
    setShowPinMap(false);
    setCorrectionError("");
    if (scroll) correctionFormRef.current?.scrollIntoView({ block: "nearest" });
  };
  const displayedAddressReview = addressReviewBatchId === health.data?.active_batch_id
    ? addressReview
    : activeAddressReview.data?.batch_id === health.data?.active_batch_id ? activeAddressReview.data : null;

  const { data, isPending, isError, error, refetch } = useQuery({
    queryKey: ["orders", search, payment, addressType, highRiskOnly, page, health.data?.active_batch_id],
    queryFn: () =>
      api.orders({
        search,
        payment,
        address_type: addressType,
        high_risk_only: highRiskOnly,
        page,
        page_size: 15,
        plan: "D",
      }),
    enabled: health.isSuccess && health.data?.status === "ok",
  });

  const stageSelectedFile = async (file: File | undefined | null) => {
    if (!file) return;
    const generation = ++reviewGeneration.current;
    setStagedCsv(null);
    setAddressReview(null);
    setAddressReviewBatchId(null);
    setAddressAcknowledged(false);
    setAddressReviewError("");
    setReviewingAddresses(false);
    setCorrectionOrderId("");
    setCorrectionEntranceId("");
    setCorrectionPostalCode("");
    setCorrectionBuildingRef("");
    setCorrectionFloorRef("");
    setCorrectionLandmarkRef("");
    setCorrectionError("");
    setConfirmDetails(false);
    setShowPinMap(false);
    setUploadErrors([]);
    setUploadSuccess("");
    setValidationSummary(null);
    const lower = file.name.toLowerCase();
    if (!lower.endsWith(".csv")) {
      setStagedCsv({
        file,
        headers: [],
        previewRows: [],
        totalOrders: 0,
        clientWarning: null,
        clientError: "Only .csv files are accepted. Download the template or sample CSV for the required schema.",
      });
      return;
    }
    if (file.size === 0) {
      setStagedCsv({
        file,
        headers: [],
        previewRows: [],
        totalOrders: 0,
        clientWarning: null,
        clientError: "The selected CSV file is empty (0 bytes).",
      });
      return;
    }
    if (file.size > MAX_CSV_BYTES) {
      setStagedCsv({
        file,
        headers: [],
        previewRows: [],
        totalOrders: 0,
        clientWarning: null,
        clientError: `File exceeds the 2 MB public upload limit (${formatBytes(file.size)}).`,
      });
      return;
    }

    let text: string;
    try {
      text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
    } catch {
      if (generation !== reviewGeneration.current) return;
      setStagedCsv({
        file, headers: [], previewRows: [], totalOrders: 0, clientWarning: null,
        clientError: "File is not valid UTF-8 CSV text. Export it as UTF-8 and select it again.",
      });
      return;
    }
    if (generation !== reviewGeneration.current) return;
    const { headers, rows, error: previewError } = parseCsvPreviewRows(text);
    let clientError: string | null = null;
    let clientWarning: string | null = null;

    if (previewError) {
      clientError = previewError;
    } else if (headers.length === 0 || rows.length === 0) {
      clientError = "CSV has no data rows. At least 1 valid delivery order row is required.";
    } else if (rows.length > MAX_CSV_ORDERS) {
      clientError = `Found ${rows.length} rows, exceeding the maximum ${MAX_CSV_ORDERS} orders per upload.`;
    } else {
      clientWarning = "Ready for server-side schema and address pin review before session-isolated optimisation.";
    }

    setStagedCsv({
      file,
      headers,
      previewRows: rows.slice(0, 5),
      totalOrders: rows.length,
      clientWarning,
      clientError,
    });
  };

  const handleFileInputChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    await stageSelectedFile(file);
    if (fileRef.current) fileRef.current.value = "";
  };

  const handleRiderValidation = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setRiderValidation(null);
    if (!file.name.toLowerCase().endsWith(".csv") || file.size > MAX_CSV_BYTES || file.size === 0) {
      setRiderValidation({
        detail: "Select a non-empty .csv rider manifest up to 2 MB.", summary: null, errors: [], ok: false,
      });
      return;
    }
    setValidatingRiders(true);
    try {
      const result = await api.validateRidersCsv(file);
      setRiderValidation({ detail: result.detail, summary: result.validation_summary, errors: [], ok: true });
    } catch (error) {
      const payload = error instanceof ApiError && error.payload && typeof error.payload === "object"
        ? (error.payload as { detail?: string | {
            detail?: string; validation_summary?: CsvValidationSummary;
            errors?: Array<{ row_number: number | null; column: string; cause: string; remedy: string }>;
          } }).detail
        : undefined;
      const result = typeof payload === "object" ? payload : undefined;
      setRiderValidation({
        detail: typeof payload === "string" ? payload : result?.detail ?? (error instanceof Error ? error.message : "Validation failed."),
        summary: result?.validation_summary ?? null,
        errors: result?.errors?.map((issue) => `${issue.row_number ?? "File"}: ${issue.column} — ${issue.cause} ${issue.remedy}`) ?? [],
        ok: false,
      });
    } finally {
      setValidatingRiders(false);
    }
  };

  const handleDrop = async (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragging(false);
    if (!uploadsAllowed || uploading) return;
    const file = e.dataTransfer.files?.[0];
    await stageSelectedFile(file);
  };

  const handleConfirmUpload = async () => {
    if (!stagedCsv || stagedCsv.clientError || uploading || applyingPin || reviewingAddresses || !addressReview ||
        (addressReview.needs_review > 0 && !addressAcknowledged)) return;
    setUploading(true);
    setUploadErrors([]);
    setUploadSuccess("");
    setDataQuality(null);
    setValidationSummary(null);
    try {
      const res = await api.uploadOrdersCsv(stagedCsv.file);
      setValidationSummary(res.validation_summary);
      setUploadSuccess(
        `Imported ${res.order_count} valid orders into temporary Custom Dataset (${res.batch_id}, v${res.version_num}).`
      );
      if (res.data_quality_report) {
        setDataQuality(res.data_quality_report);
      }
      setAddressReview(res.address_review);
      setAddressReviewBatchId(res.batch_id);
      setStagedCsv(null);
      setPage(1);
      await refreshBatch();
    } catch (err) {
      if (err instanceof ApiError && err.payload && typeof err.payload === "object") {
        const d = (
          err.payload as {
            detail?:
              | string
              | {
                  detail?: string;
                  message?: string;
                  errors?: Array<{ row_number: number | null; column: string; cause: string; remedy: string }>;
                  validation_summary?: CsvValidationSummary;
                };
          }
        ).detail;
        if (typeof d === "object" && d?.validation_summary) {
          setValidationSummary(d.validation_summary);
        }
        if (typeof d === "object" && d?.errors?.length) {
          setUploadErrors(d.errors);
        } else {
          const msg = typeof d === "string" ? d : d?.detail ?? d?.message ?? err.message;
          setUploadErrors([{ row_number: null, column: "*", cause: msg, remedy: "Check CSV limits, rate limits, or job status." }]);
        }
      } else {
        setUploadErrors([{ row_number: null, column: "*", cause: err instanceof ApiError ? err.message : "Upload failed.", remedy: "Check the connection and retry." }]);
      }
    } finally {
      setUploading(false);
    }
  };

  const handleAddressReview = async () => {
    if (!stagedCsv || stagedCsv.clientError || reviewingAddresses || applyingPin) return;
    const generation = ++reviewGeneration.current;
    setReviewingAddresses(true);
    setAddressReview(null);
    setAddressAcknowledged(false);
    setAddressReviewError("");
    try {
      const result = await api.reviewOrderAddresses(stagedCsv.file);
      if (generation === reviewGeneration.current) setAddressReview(result);
    } catch (error) {
      if (generation === reviewGeneration.current) {
        setAddressReviewError(addressReviewFailure(error));
      }
    } finally {
      if (generation === reviewGeneration.current) setReviewingAddresses(false);
    }
  };

  const handleApplyPinCorrection = async () => {
    if (!stagedCsv || !correctionOrderId || applyingPin) return;
    setApplyingPin(true);
    setCorrectionError("");
    try {
      const expectedGeneration = reviewGeneration.current;
      const lat = Number(correctionLat);
      const lon = Number(correctionLon);
      if (!correctionLat.trim() || !correctionLon.trim()) throw new Error("Enter both pin coordinates.");
      const original = new TextDecoder("utf-8", { fatal: true }).decode(await stagedCsv.file.arrayBuffer());
      if (reviewGeneration.current !== expectedGeneration) return;
      const revised = updateEntrancePinCsv(original, correctionOrderId, lat, lon, confirmDetails, correctionEntranceId, {
        postal_code: correctionPostalCode,
        building_ref: correctionBuildingRef,
        floor_ref: correctionFloorRef,
        landmark_ref: correctionLandmarkRef,
      });
      const file = new File([revised], stagedCsv.file.name, { type: "text/csv" });
      // Validate the candidate before replacing the current, reviewed file.
      const report = await api.reviewOrderAddresses(file);
      if (reviewGeneration.current !== expectedGeneration) return;
      await stageSelectedFile(file);
      if (reviewGeneration.current !== expectedGeneration + 1) return;
      setAddressReview(report);
    } catch (error) {
      setCorrectionError(addressReviewFailure(error));
    } finally {
      setApplyingPin(false);
    }
  };

  const handleResetToDemo = async () => {
    setResettingDemo(true);
    setUploadErrors([]);
    setValidationSummary(null);
    try {
      await api.resetDemo();
      setStagedCsv(null);
      reviewGeneration.current += 1;
      setAddressReview(null);
      setAddressReviewBatchId(null);
      setAddressAcknowledged(false);
      setDataQuality(null);
      setConfirmingReset(false);
      setUploadSuccess("Restored the 60-order synthetic Bengaluru demo dataset.");
      setPage(1);
      await refreshBatch();
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Failed to reset demo dataset.";
      setUploadErrors([{ row_number: null, column: "*", cause: msg, remedy: "Try again shortly." }]);
    } finally {
      setResettingDemo(false);
    }
  };

  const totalPages = Math.max(1, Math.ceil((data?.total ?? 0) / 15));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Orders Management</h1>
          <p className="text-xs text-slate-500 mt-0.5">
            Upload your order CSV, review its details and create a delivery plan.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={fileRef}
            type="file"
            accept=".csv,text/csv"
            onChange={handleFileInputChange}
            className="hidden"
            data-testid="csv-file-input"
          />
          <Button
            size="sm"
            variant="primary"
            onClick={() => fileRef.current?.click()}
            disabled={!uploadsAllowed || uploading}
            data-testid="browse-csv-button"
          >
            <Upload className="h-3.5 w-3.5" />
            {uploading ? "Validating & Optimising..." : "Browse CSV"}
          </Button>
          <a href={api.templateUrl()} download>
            <Button size="sm" variant="outline">
              <Download className="h-3.5 w-3.5" />
              CSV Template
            </Button>
          </a>
          <a href={api.sampleCsvUrl()} download="sample_20_orders.csv" data-testid="download-sample-csv">
            <Button size="sm" variant="outline">
              <Download className="h-3.5 w-3.5" />
              Sample CSV (20 Orders)
            </Button>
          </a>
          <a href={api.exportUrl("orders", "D")} download>
            <Button size="sm" variant="outline">
              <Download className="h-3.5 w-3.5" />
              Export Active CSV
            </Button>
          </a>
          {isCustomDataset && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setConfirmingReset(true)}
              disabled={resettingDemo}
              data-testid="reset-demo-dataset-btn"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Reset to Demo Dataset
            </Button>
          )}
        </div>
      </div>

      {/* Confirmation Banner for Resetting Demo Dataset */}
      {confirmingReset && (
        <div
          className="rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-xs text-amber-950 flex flex-wrap items-center justify-between gap-3"
          data-testid="reset-demo-confirm-bar"
        >
          <span>
            Restore the 60-order synthetic Bengaluru demo dataset and discard your temporary session upload?
          </span>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="primary"
              onClick={handleResetToDemo}
              disabled={resettingDemo}
              data-testid="confirm-reset-demo-btn"
            >
              {resettingDemo ? "Restoring..." : "Confirm Reset"}
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => setConfirmingReset(false)}
              disabled={resettingDemo}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}

      {/* Controlled Session Upload Dropzone & Privacy Notice */}
      <Card>
        <CardContent className="p-4 space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-2 rounded-md border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-900">
            <div className="flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 shrink-0 text-amber-700" />
              <span>
                Use synthetic or anonymised data only. Uploaded orders are temporary and limited to your current session.
              </span>
            </div>
            <span className="text-[11px] font-medium text-amber-800">
              Max 2 MB · Max 200 orders · 5 uploads/min
            </span>
          </div>

          {!health.isPending && !uploadsAllowed ? (
            <div className="rounded-md border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-600">
              CSV upload is currently disabled on this deployment (`RAAHI_ALLOW_CSV_UPLOADS` is off). You can still download the templates or explore the synthetic demo.
            </div>
          ) : (
            <div
              onDragOver={(e) => {
                e.preventDefault();
                if (uploadsAllowed && !uploading) setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={handleDrop}
              data-testid="csv-dropzone"
              className={`rounded-md border-2 border-dashed px-4 py-4 text-center transition-colors ${
                dragging
                  ? "border-teal-600 bg-teal-50/60"
                  : "border-slate-300 bg-slate-50/50 hover:border-slate-400"
              }`}
            >
              <div className="flex flex-col sm:flex-row items-center justify-center gap-3 text-xs text-slate-600">
                <FileSpreadsheet className="h-5 w-5 text-teal-700 shrink-0" />
                <span>
                  Drag and drop a dispatch `.csv` file here, or{" "}
                  <button
                    type="button"
                    onClick={() => fileRef.current?.click()}
                    disabled={!uploadsAllowed || uploading}
                    className="font-semibold text-teal-700 underline underline-offset-2 hover:text-teal-800"
                  >
                    browse from your computer
                  </button>
                  . Need a quick test? Download the{" "}
                  <a
                    href={api.sampleCsvUrl()}
                    download="sample_20_orders.csv"
                    className="font-semibold text-teal-700 underline underline-offset-2 hover:text-teal-800"
                  >
                    20-order sample CSV
                  </a>
                  .
                </span>
              </div>
            </div>
          )}

          {stagedCsv && (
            <div
              className="rounded-md border border-slate-200 bg-white p-3 space-y-3"
              data-testid="staged-csv-preview"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="font-semibold text-slate-900">{stagedCsv.file.name}</span>
                  <Badge variant="neutral">{formatBytes(stagedCsv.file.size)}</Badge>
                  <Badge variant={stagedCsv.clientError ? "red" : "teal"}>
                    {stagedCsv.totalOrders} orders detected
                  </Badge>
                </div>
                <div className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={handleAddressReview}
                    disabled={Boolean(stagedCsv.clientError) || reviewingAddresses || applyingPin || uploading}
                  >
                    {reviewingAddresses ? "Checking pins..." : "Review address pins"}
                  </Button>
                  <Button
                    size="sm"
                    variant="primary"
                    onClick={handleConfirmUpload}
                    disabled={Boolean(stagedCsv.clientError) || uploading || applyingPin || reviewingAddresses || !addressReview ||
                      (addressReview.needs_review > 0 && !addressAcknowledged)}
                    data-testid="confirm-upload-btn"
                  >
                    <Upload className="h-3.5 w-3.5" />
                    {uploading ? "Uploading & Optimising..." : "Confirm Upload & Plan"}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      reviewGeneration.current += 1;
                      setStagedCsv(null);
                      setAddressReview(null);
                      setAddressReviewBatchId(null);
                      setAddressAcknowledged(false);
                    }}
                    disabled={uploading}
                    data-testid="cancel-upload-btn"
                  >
                    <X className="h-3.5 w-3.5" />
                    Cancel
                  </Button>
                </div>
              </div>

              {stagedCsv.clientError ? (
                <div className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
                  {stagedCsv.clientError}
                </div>
              ) : (
                stagedCsv.clientWarning && (
                  <div className="rounded border border-teal-200 bg-teal-50 px-3 py-1.5 text-xs text-teal-900">
                    {stagedCsv.clientWarning} Showing first {stagedCsv.previewRows.length} of{" "}
                    {stagedCsv.totalOrders} rows:
                  </div>
                )
              )}

              {!addressReview && !addressReviewError && !stagedCsv.clientError && (
                <p className="text-xs text-amber-800">Review address pins before creating the route plan.</p>
              )}
              {addressReviewError && <p className="text-xs text-red-800" role="alert">{addressReviewError}</p>}
              {addressReview && (
                <div className="space-y-2 rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-950" data-testid="address-review">
                  <p className="font-medium">Address review: {addressReview.needs_review} of {addressReview.total_orders} orders need a pin or entrance check.</p>
                  <p>{addressReview.basis}</p>
                  <AddressScores report={addressReview} />
                  {addressReview.needs_review > 0 && <details open>
                    <summary className="cursor-pointer font-medium">Review all {addressReview.needs_review} flagged orders</summary>
                    <div className="mt-1 max-h-64 space-y-1 overflow-y-auto">
                      {addressReview.items.filter((item) => item.confidence === "needs_review").map((item) => (
                        <div key={item.order_id} className="border-t border-amber-200 pt-1">
                          <strong>{item.order_id} / {item.entrance_id}</strong> ({item.lat.toFixed(5)}, {item.lon.toFixed(5)}){item.postal_code && ` · PIN ${item.postal_code}`}: {item.reasons.join(" ")}
                          {item.nearby_entrance_ids.length > 0 && ` Nearby entrances: ${item.nearby_entrance_ids.join(", ")}.`}
                          {item.possible_alias_ids.length > 0 && ` Similar labels: ${item.possible_alias_ids.join(", ")}.`}
                          {item.possible_typo_ids.length > 0 && ` Possible label typos: ${item.possible_typo_ids.join(", ")}.`}
                          <button type="button" className="ml-2 underline" onClick={() => selectCorrectionOrder(item.order_id, true)}>
                            Edit this order
                          </button>
                        </div>
                      ))}
                    </div>
                  </details>}
                  <div ref={correctionFormRef} className="space-y-2 border-t border-amber-200 pt-2">
                      <p className="font-medium">Correct an entrance or pin in the staged CSV</p>
                      <label className="block">Reuse a saved Raahi pin file locally
                        <input type="file" accept=".json" className="block my-1" onChange={async event => {
                          const file = event.target.files?.[0];
                          event.target.value = "";
                          setSavedPins([]);
                          setPinFileError("");
                          if (!file) return;
                          try {
                            if (file.size > MAX_CSV_BYTES) throw new Error();
                            setSavedPins(readPins(await file.text()));
                          } catch {
                            setPinFileError("Choose a valid Raahi pin JSON file under 2 MB.");
                          }
                        }} />
                      </label>
                      {pinFileError && <p role="alert">{pinFileError}</p>}
                      {savedPins.length > 0 && <div className="rounded bg-white p-2">
                        <button type="button" className="float-right underline" onClick={() => setSavedPins([])}>Clear file</button>
                        {!selectedPin ? "Select an order to compare saved pins." : !suggestion ?
                          "No unambiguous match for this entrance, PIN and building." :
                          <div>Saved pin for {suggestion.entrance_id}: {suggestion.lat}, {suggestion.lon}.
                            {!suggestion.postal_code && !suggestion.building_ref && " ID only. Check that the same code still refers to this entrance."}
                            <button type="button" className="block underline" disabled={applyingPin || uploading}
                              onClick={() => {
                                setCorrectionLat(String(suggestion.lat));
                                setCorrectionLon(String(suggestion.lon));
                                setConfirmDetails(false);
                              }}>Preview saved coordinates in form</button>
                          </div>}
                      </div>}
                      <p>If the entrance ID stays the same, coordinates change for every order at that entrance. Changing the ID moves only the selected order and its pin. Check the physical entrance first. Your local file stays unchanged; export the active CSV after upload to keep corrections.</p>
                      <div className="flex flex-wrap items-end gap-2">
                        <label>Order
                          <select value={correctionOrderId} onChange={(event) => selectCorrectionOrder(event.target.value)} className="ml-1 rounded border border-amber-300 bg-white p-1">
                            <option value="">Select order</option>
                            {addressReview.items.map((item) => (
                              <option key={item.order_id} value={item.order_id}>{item.order_id} / {item.entrance_id}</option>
                            ))}
                          </select>
                        </label>
                        <label>Entrance ID <input type="text" value={correctionEntranceId} onChange={(event) => setCorrectionEntranceId(event.target.value)} maxLength={64} className="w-32 rounded border border-amber-300 bg-white p-1" /></label>
                        <label>Latitude <input type="number" step="any" value={correctionLat} onChange={(event) => setCorrectionLat(event.target.value)} className="w-28 rounded border border-amber-300 bg-white p-1" /></label>
                        <label>Longitude <input type="number" step="any" value={correctionLon} onChange={(event) => setCorrectionLon(event.target.value)} className="w-28 rounded border border-amber-300 bg-white p-1" /></label>
                      </div>
                      <div className="flex flex-wrap items-end gap-2">
                        <label>Postal PIN <input type="text" inputMode="numeric" maxLength={6} value={correctionPostalCode} onChange={(event) => setCorrectionPostalCode(event.target.value)} className="w-28 rounded border border-amber-300 bg-white p-1" /></label>
                        <label>Building ref <input type="text" maxLength={64} value={correctionBuildingRef} onChange={(event) => setCorrectionBuildingRef(event.target.value)} className="w-28 rounded border border-amber-300 bg-white p-1" /></label>
                        <label>Floor ref <input type="text" maxLength={64} value={correctionFloorRef} onChange={(event) => setCorrectionFloorRef(event.target.value)} className="w-28 rounded border border-amber-300 bg-white p-1" /></label>
                        <label>Landmark ref <input type="text" maxLength={64} value={correctionLandmarkRef} onChange={(event) => setCorrectionLandmarkRef(event.target.value)} className="w-28 rounded border border-amber-300 bg-white p-1" /></label>
                      </div>
                      <p>These optional fields accept pseudonymous codes only. Keep names, phone numbers, and verbatim addresses in your private source system.</p>
                      <label className="flex items-start gap-2"><input type="checkbox" checked={confirmDetails} onChange={(event) => setConfirmDetails(event.target.checked)} />I separately confirmed building, floor, and entrance details for this order; set its address_complete flag to 1.</label>
                      {correctionOrderId && (
                        <div className="space-y-2">
                          {cartoMapConfigured ? (
                            <>
                              <p>Opening the optional CARTO basemap sends tile requests for the viewed area to CARTO. It does not send the order ID or the CSV. The numeric fields work without the map.</p>
                              <Button size="sm" variant="outline" onClick={() => setShowPinMap((open) => !open)} disabled={
                                !correctionLat.trim() || !correctionLon.trim() ||
                                !Number.isFinite(Number(correctionLat)) || !Number.isFinite(Number(correctionLon)) ||
                                Number(correctionLat) < -90 || Number(correctionLat) > 90 ||
                                Number(correctionLon) < -180 || Number(correctionLon) > 180 ||
                                (Math.abs(Number(correctionLat)) < 0.0001 && Math.abs(Number(correctionLon)) < 0.0001)
                              }>{showPinMap ? "Close map" : "Open map to review pin"}</Button>
                              {showPinMap && <AddressPinMap key={correctionOrderId} lat={Number(correctionLat)} lon={Number(correctionLon)} onPick={(nextLat, nextLon) => {
                                setCorrectionLat(nextLat.toFixed(6));
                                setCorrectionLon(nextLon.toFixed(6));
                              }} />}
                            </>
                          ) : <p>Map review is unavailable until a CARTO basemap key is configured. Enter verified coordinates directly, or correct the source CSV.</p>}
                        </div>
                      )}
                      <Button size="sm" variant="outline" onClick={handleApplyPinCorrection} disabled={!correctionOrderId || applyingPin || uploading}>
                        {applyingPin ? "Updating staged CSV..." : "Apply changes and recheck CSV"}
                      </Button>
                      {correctionError && <p role="alert" className="text-red-800">{correctionError}</p>}
                  </div>
                  {addressReview.needs_review > 0 && (
                    <label className="flex items-start gap-2">
                      <input type="checkbox" checked={addressAcknowledged} onChange={(event) => setAddressAcknowledged(event.target.checked)} />
                      <span>I reviewed these warnings and accept planning with unverified pins. To correct other CSV fields, edit the source CSV and select it again before upload.</span>
                    </label>
                  )}
                </div>
              )}

              {stagedCsv.headers.length > 0 && stagedCsv.previewRows.length > 0 && (
                <div className="overflow-x-auto border border-slate-200 rounded">
                  <table className="w-full text-[11px] tabular-nums">
                    <thead className="bg-slate-50 text-slate-700 border-b border-slate-200">
                      <tr>
                        {stagedCsv.headers.map((h, i) => (
                          <th key={i} className="px-2 py-1.5 text-left font-medium whitespace-nowrap">
                            {h}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {stagedCsv.previewRows.map((row, rIdx) => (
                        <tr key={rIdx} className="hover:bg-slate-50/70">
                          {stagedCsv.headers.map((_, cIdx) => (
                            <td key={cIdx} className="px-2 py-1 text-slate-700 whitespace-nowrap font-mono">
                              {row[cIdx] ?? ""}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </CardContent>
      </Card>


      <Card>
        <CardHeader className="py-3">
          <CardTitle>Check rider list</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-xs text-slate-700">
          <p>Check a rider CSV for roster errors. This does not import riders or change the active plan.</p>
          <input
            type="file" accept=".csv,text/csv" aria-label="Validate rider manifest CSV"
            disabled={!uploadsAllowed || validatingRiders} onChange={handleRiderValidation}
            className="block w-full max-w-sm text-xs file:mr-3 file:rounded file:border file:border-slate-300 file:bg-slate-50 file:px-2 file:py-1"
          />
          {!uploadsAllowed && <p>CSV validation is disabled on this deployment.</p>}
          {validatingRiders && <p>Validating rider manifest...</p>}
          {riderValidation && (
            <div className={`rounded border p-2 ${riderValidation.ok ? "border-teal-200 bg-teal-50" : "border-amber-200 bg-amber-50"}`}>
              <p>{riderValidation.detail}</p>
              {riderValidation.summary && (
                <p className="mt-1 tabular-nums">
                  Total {riderValidation.summary.total_records} · Valid {riderValidation.summary.valid_records} · Invalid {riderValidation.summary.invalid_records} · Duplicate IDs {riderValidation.summary.duplicate_records}
                </p>
              )}
              {riderValidation.errors.length > 0 && (
                <ul className="mt-1 list-disc pl-4">
                  {riderValidation.errors.map((issue, index) => <li key={index}>{issue}</li>)}
                </ul>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      {uploadSuccess && (
        <div className="rounded-md border border-teal-200 bg-teal-50 px-4 py-2.5 text-sm text-teal-900 flex items-center gap-2">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{uploadSuccess}</span>
        </div>
      )}

      {!stagedCsv && isCustomDataset && displayedAddressReview && (
        <div className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-950">
          <p>Active batch: {displayedAddressReview.needs_review} of {displayedAddressReview.total_orders} addresses flagged for manual review. The other {displayedAddressReview.unverified_pins} pins have not been verified by a person or geocoder either.</p>
          <AddressScores report={displayedAddressReview} />
          {displayedAddressReview.needs_review > 0 && (
            <details className="mt-2">
              <summary className="cursor-pointer font-medium">View flagged orders and reasons</summary>
              <ul className="mt-1 max-h-64 space-y-1 overflow-y-auto">
                {displayedAddressReview.items.filter((item) => item.confidence === "needs_review").map((item) => (
                  <li key={item.order_id}><strong>{item.order_id} / {item.entrance_id}</strong>{item.postal_code && ` · PIN ${item.postal_code}`}: {item.reasons.join(" ")}{item.nearby_entrance_ids.length > 0 && ` Nearby entrances: ${item.nearby_entrance_ids.join(", ")}.`}{item.possible_alias_ids.length > 0 && ` Similar labels: ${item.possible_alias_ids.join(", ")}.`}{item.possible_typo_ids.length > 0 && ` Possible label typos: ${item.possible_typo_ids.join(", ")}.`}</li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}

      {validationSummary && (
        <Card data-testid="csv-validation-summary" className={uploadErrors.length ? "border-amber-200" : "border-teal-200"}>
          <CardHeader className="py-2.5">
            <CardTitle>CSV Validation Summary</CardTitle>
          </CardHeader>
          <CardContent className="text-xs space-y-2">
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 tabular-nums">
              <div>Total: <b>{validationSummary.total_records}</b></div>
              <div>Valid: <b>{validationSummary.valid_records}</b></div>
              <div>Invalid: <b>{validationSummary.invalid_records}</b></div>
              <div>Duplicate IDs: <b>{validationSummary.duplicate_records}</b></div>
              <div>Needs correction: <b>{validationSummary.manual_correction_records}</b></div>
            </div>
            {uploadErrors.length > 0 && <p>No rows were imported. Follow the issue details and submit the complete batch again.</p>}
          </CardContent>
        </Card>
      )}

      {dataQuality && (
        <Card data-testid="data-quality-report" className="border-teal-200 bg-white">
          <CardHeader className="py-2.5 flex flex-row flex-wrap items-center justify-between gap-2">
            <CardTitle>Post-Upload Data Quality Report ({dataQuality.filename})</CardTitle>
            <Badge variant="teal">{dataQuality.data_origin}</Badge>
          </CardHeader>
          <CardContent className="text-xs space-y-2">
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 tabular-nums">
              <div>Rows: <b>{dataQuality.row_count}</b></div>
              <div>Unique Gates: <b>{dataQuality.unique_entrances}</b> ({dataQuality.avg_parcels_per_entrance}/gate)</div>
              <div>COD Share: <b>{dataQuality.cod_share_pct}%</b></div>
              <div>Incomplete Addr: <b>{dataQuality.address_incomplete_pct}%</b></div>
              <div>Cold-Start: <b>{dataQuality.cold_start_pct}%</b></div>
              <div>Unknown Pref: <b>{dataQuality.unknown_preferred_slot_pct}%</b></div>
              <div>Weight Range: <b>{dataQuality.weight_min_g}–{dataQuality.weight_max_g} g</b></div>
              <div>Window Span: <b>{dataQuality.window_span_ist}</b></div>
            </div>
            {dataQuality.warnings.length > 0 && (
              <div className="rounded bg-amber-50 border border-amber-200 px-3 py-1.5 text-amber-900">
                {dataQuality.warnings.join(" ")}
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {uploadErrors.length > 0 && (
        <Card className="border-red-200 bg-red-50/40">
          <CardHeader className="border-red-200">
            <CardTitle className="text-red-800 flex items-center gap-2">
              <AlertCircle className="h-4 w-4" />
              CSV Upload Issues ({uploadErrors.length}) - Previous Valid Batch Preserved
            </CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <table className="w-full text-xs">
              <thead className="bg-red-100/60 text-red-900">
                <tr>
                  <th className="px-3 py-2 text-left">Row</th>
                  <th className="px-3 py-2 text-left">Column</th>
                  <th className="px-3 py-2 text-left">Cause</th>
                  <th className="px-3 py-2 text-left">Remedy</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-red-100">
                {uploadErrors.map((e, i) => (
                  <tr key={i}>
                    <td className="px-3 py-1.5 font-medium">{e.row_number ?? "File"}</td>
                    <td className="px-3 py-1.5 font-mono">{e.column}</td>
                    <td className="px-3 py-1.5">{e.cause}</td>
                    <td className="px-3 py-1.5 text-slate-700">{e.remedy}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      )}

      {/* Search & Filters */}
      <Card className="p-3">
        <div className="grid grid-cols-1 sm:grid-cols-4 gap-3 items-end">
          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">Search Order / Gate</label>
            <div className="relative">
              <Search className="h-4 w-4 text-slate-400 absolute left-2.5 top-2.5" />
              <input
                type="text"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(1);
                }}
                placeholder="Order or entrance ID..."
                className="w-full h-9 rounded-md border border-slate-300 bg-white pl-8 pr-3 text-sm"
              />
            </div>
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">Payment</label>
            <select
              value={payment}
              onChange={(e) => {
                setPayment(e.target.value);
                setPage(1);
              }}
              className="w-full h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
            >
              <option value="all">All Payment Types</option>
              <option value="COD">COD</option>
              <option value="prepaid">Prepaid</option>
            </select>
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">Address Type</label>
            <select
              value={addressType}
              onChange={(e) => {
                setAddressType(e.target.value);
                setPage(1);
              }}
              className="w-full h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
            >
              <option value="all">All Address Types</option>
              <option value="home">Home</option>
              <option value="office">Office</option>
            </select>
          </div>
          <label className="flex items-center gap-2 h-9 px-2 text-sm text-slate-700 cursor-pointer">
            <input
              type="checkbox"
              checked={highRiskOnly}
              onChange={(e) => {
                setHighRiskOnly(e.target.checked);
                setPage(1);
              }}
              className="rounded border-slate-300"
            />
            High-risk orders only
          </label>
        </div>
      </Card>

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
        <Card className="xl:col-span-8">
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle>Active Orders ({data ? data.total : "—"})</CardTitle>
            <div className="flex items-center gap-2 text-xs text-slate-600">
              <Button
                size="sm"
                variant="outline"
                disabled={!data || page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Prev
              </Button>
              <span>
                {data ? `Page ${page} / ${totalPages}` : `Loading page ${page}…`}
              </span>
              <Button
                size="sm"
                variant="outline"
                disabled={!data || page >= totalPages}
                onClick={() => setPage((p) => p + 1)}
              >
                Next
              </Button>
            </div>
          </CardHeader>
          <CardContent className="p-0">
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                  <tr>
                    <th className="px-3 py-2 text-left">Order</th>
                    <th className="px-3 py-2 text-left">Gate</th>
                    <th className="px-3 py-2 text-right">Wt (g)</th>
                    <th className="px-3 py-2 text-left">Promise (local time)</th>
                    <th className="px-3 py-2 text-left">Payment</th>
                    <th className="px-3 py-2 text-left">Rider / ETA</th>
                    <th className="px-3 py-2 text-right">Simulated risk</th>
                    <th className="px-3 py-2 text-left">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {isPending && (
                    <tr>
                      <td colSpan={8} className="px-3 py-6 text-center text-slate-500">
                        Loading orders...
                      </td>
                    </tr>
                  )}
                  {isError && (
                    <tr><td colSpan={8} className="px-3 py-6 text-center text-amber-800">{error?.message ?? "Orders are temporarily unavailable."} <button type="button" className="underline" onClick={() => void refetch()}>Retry</button></td></tr>
                  )}
                  {(data?.items ?? []).map((o) => (
                    <tr
                      key={o.order_id}
                      onClick={() => setSelectedOrder(o)}
                      className={`cursor-pointer hover:bg-slate-50 ${
                        selectedOrder?.order_id === o.order_id ? "bg-teal-50/50" : ""
                      }`}
                    >
                      <td className="px-3 py-2 font-semibold text-slate-900">{o.order_id}</td>
                      <td className="px-3 py-2 text-slate-600">{o.entrance_id}</td>
                      <td className="px-3 py-2 text-right tabular-nums">{o.weight_g}</td>
                      <td className="px-3 py-2 tabular-nums">
                        {o.window_start_ist}–{o.window_end_ist}
                        {o.has_confirmation && (
                          <Badge variant="teal" className="ml-1">
                            Conf
                          </Badge>
                        )}
                      </td>
                      <td className="px-3 py-2">
                        <Badge variant={o.payment === "COD" ? "amber" : "neutral"}>
                          {o.payment}
                        </Badge>
                      </td>
                      <td className="px-3 py-2 text-slate-700">
                        {o.assigned_rider ? `${o.assigned_rider} · ${o.eta_ist}` : "Unassigned"}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">
                        {scores.get(o.order_id)?.review && <div className="mb-1"><Badge variant="amber">Historical review</Badge></div>}
                        {o.failure_prob !== null ? `${(o.failure_prob * 100).toFixed(1)}%` : "—"}
                      </td>
                      <td className="px-3 py-2">
                        <Badge
                          variant={
                            o.delivery_status === "delivered"
                              ? "teal"
                              : o.delivery_status === "failed"
                              ? "red"
                              : "neutral"
                          }
                        >
                          {o.delivery_status}
                        </Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>

        <Card className="xl:col-span-4">
          <CardHeader>
            <CardTitle>Order Details</CardTitle>
          </CardHeader>
          <CardContent>
            {!selectedOrder ? (
              <p className="text-xs text-slate-500">
                Select any row from the table to inspect coordinates, customer history, promised vs confirmed windows, and risk details.
              </p>
            ) : (
              <dl className="space-y-2 text-xs">
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Order ID</dt>
                  <dd className="font-semibold text-slate-900">{selectedOrder.order_id}</dd>
                </div>
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Entrance &amp; Coords</dt>
                  <dd className="font-mono">
                    {selectedOrder.entrance_id} ({selectedOrder.lat.toFixed(4)}, {selectedOrder.lon.toFixed(4)})
                  </dd>
                </div>
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Postal PIN</dt>
                  <dd>{selectedOrder.postal_code || "Not provided"}</dd>
                </div>
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Address refs</dt>
                  <dd>{[selectedOrder.building_ref, selectedOrder.floor_ref, selectedOrder.landmark_ref].filter(Boolean).join(" / ") || "Not provided"}</dd>
                </div>
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Promised Window</dt>
                  <dd>{selectedOrder.window_start_ist}–{selectedOrder.window_end_ist} local time</dd>
                </div>
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Effective Window</dt>
                  <dd>{selectedOrder.effective_start_ist}–{selectedOrder.effective_end_ist} local time</dd>
                </div>
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Address Quality</dt>
                  <dd>
                    {selectedOrder.address_type} ·{" "}
                    {selectedOrder.address_complete === 1 ? "Complete" : "Incomplete"}
                  </dd>
                </div>
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Prior History (F / A)</dt>
                  <dd>
                    {selectedOrder.prior_failures} / {selectedOrder.prior_attempts} (pref:{" "}
                    {selectedOrder.preferred_slot})
                  </dd>
                </div>
                <div className="flex justify-between py-1 border-b border-slate-100">
                  <dt className="text-slate-500">Assigned Stop</dt>
                  <dd>
                    {selectedOrder.assigned_rider ?? "Unassigned"} ·{" "}
                    {selectedOrder.assigned_visit_id ?? "—"} ({selectedOrder.eta_ist ?? "—"} local time)
                  </dd>
                </div>
                <div className="flex justify-between py-1">
                  <dt className="text-slate-500">Simulated Failure Risk</dt>
                  <dd className="font-semibold text-amber-700">
                    {selectedOrder.failure_prob !== null
                      ? `${(selectedOrder.failure_prob * 100).toFixed(1)}%`
                      : "Unavailable"}
                  </dd>
                </div>
                {screening && <div className="mt-2 rounded border border-teal-200 p-2">
                  <dt className="font-medium">Historical Amazon screening</dt>
                  <dd>{scores.has(selectedOrder.order_id) ? (scores.get(selectedOrder.order_id)!.probability * 100).toFixed(1) + "% estimated first-observed failure probability" : "No unambiguous historical score available."}</dd>
                  <dd className="text-slate-500 mt-1">{screening.split} sample / {screening.date}. Research only; not a new customer prediction or route decision. <a className="underline" href="/risk">See evidence</a>.</dd>
                </div>}
              </dl>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
