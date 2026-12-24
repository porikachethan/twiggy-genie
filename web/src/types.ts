// These mirror what the FastAPI app sends. See app/services, app/agent/genie.py
// and app/schemas.py.

export const CITIES = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"] as const;

export const DIETS = [
  { value: "veg", label: "Vegetarian" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-vegetarian" },
] as const;

export const ALLERGENS = [
  { value: "peanut", label: "Peanut" },
  { value: "tree_nut", label: "Tree nut" },
  { value: "dairy", label: "Dairy" },
  { value: "gluten", label: "Gluten" },
  { value: "soy", label: "Soy" },
  { value: "egg", label: "Egg" },
  { value: "shellfish", label: "Shellfish" },
] as const;

export interface Profile {
  address: string | null;
  lat: number | null;
  lng: number | null;
  city: string | null;
  diet: string | null;
  allergens: string[];
  budget: number | null;
}

export type ProfileUpdate = Pick<
  Profile,
  "address" | "city" | "diet" | "allergens" | "budget"
>;

export interface LineItem {
  dish_id: string;
  name: string;
  price: number;
  quantity: number;
  line_total: number;
}

export interface Cart {
  restaurant: { id: string; name: string; is_open: boolean } | null;
  items: LineItem[];
  total: number;
}

export interface Preview {
  restaurant: { id: string; name: string };
  items: LineItem[];
  total: number;
  eta_minutes: number;
  address: string | null;
  lat: number;
  lng: number;
  expires_at: string;
}

export interface HistoryMessage {
  role: "user" | "assistant";
  content: string;
  created_at: string;
}

export type ChatEvent =
  | { event: "token"; data: { text: string } }
  | { event: "tool_start"; data: { name: string } }
  | {
      event: "tool_end";
      data: { name: string; args: Record<string, unknown>; ms: number; ok: boolean };
    }
  | { event: "cart"; data: Cart }
  | { event: "preview"; data: Preview }
  | { event: "order"; data: { order_id: number; status: string; total: number } }
  | { event: "error"; data: { message: string } }
  | { event: "done"; data: { tool_calls: number; tokens: number; latency_ms: number } };

export const STAGES = [
  { status: "PLACED", label: "Placed" },
  { status: "ACCEPTED", label: "Accepted" },
  { status: "PREPARING", label: "Preparing" },
  { status: "OUT_FOR_DELIVERY", label: "On the way" },
  { status: "DELIVERED", label: "Delivered" },
] as const;

export type OrderStatus = (typeof STAGES)[number]["status"] | "CANCELLED";

export interface OrderEvent {
  event: "status";
  data: { order_id: number; status: OrderStatus };
}

const rupees = new Intl.NumberFormat("en-IN");
export const money = (amount: number) => `₹${rupees.format(amount)}`;
