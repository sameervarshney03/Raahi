import type { SimulationStateResponse } from "@/types/raahi";

export const categories = {
  vehicle_breakdown: "Vehicle breakdown",
  customer_unavailable: "Customer unavailable",
  road_closure: "Road closure",
  failed_delivery: "Failed delivery attempt",
};

export type Category = keyof typeof categories;
export type Report = {
  batch_id: string;
  simulation_id: string;
  rider_id: string;
  category: Category;
  idempotency_key: string;
  description: string;
  order_id?: string;
  failure_reason?: string;
  from_loc?: string;
  to_loc?: string;
  new_start_ist?: string;
  new_end_ist?: string;
};

export type Incident = Omit<Report, "idempotency_key"> & {
  incident_id: string;
  status: "reported" | "acknowledged" | "proposal_pending" | "recovery_accepted" | "recovery_rejected" | "dismissed" | "expired";
  created_at: string;
  priority: string;
  proposal_id: string | null;
  affected: string[];
  exceptions: string[];
  history: { at: string; message: string }[];
};

export type IncidentAction = "acknowledge" | "propose-recovery" | "dismiss";
export type IncidentResult = { incident: Incident; simulation?: SimulationStateResponse };
