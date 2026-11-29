export type HermesConnectionState =
  | "connecting"
  | "connected"
  | "disconnected"
  | "pairing_required";

export interface HermesFrame {
  type: string;
  request_id?: string;
  session_id?: string;
  payload: Record<string, unknown>;
}

export interface HermesHistoryMessage {
  id?: string;
  role?: string;
  content?: unknown;
  text?: unknown;
}
