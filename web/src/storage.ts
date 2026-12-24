// localStorage can throw, for example when site data is blocked.

export const TOKEN_KEY = "twiggy.token";
// The API has no list of orders, so remember which ones to follow after a reload.
export const ORDERS_KEY = "twiggy.orders";

export function load<T>(key: string, fallback: T): T {
  try {
    const value = localStorage.getItem(key);
    return value === null ? fallback : (JSON.parse(value) as T);
  } catch {
    return fallback;
  }
}

export function save(key: string, value: unknown): void {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Carry on without remembering it.
  }
}
