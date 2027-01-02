// The only place that talks to the backend. Page and API share one address, so paths are relative.

const TOKEN_KEY = "zapishi.token";

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

// sessionStorage: the token disappears when the tab is closed. It can throw (private mode), so guard it.
export function getToken() {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setToken(token) {
  try {
    if (token) sessionStorage.setItem(TOKEN_KEY, token);
    else sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* no storage: the session lasts until the page is reloaded */
  }
}

async function request(path, { method = "GET", body, token = getToken() } = {}) {
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (token) headers.Authorization = `Bearer ${token}`;

  let response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network");
  }

  let data = null;
  try {
    data = await response.json();
  } catch {
    /* an empty or non-JSON answer */
  }
  if (!response.ok) {
    throw new ApiError(response.status, (data && data.error) || `HTTP ${response.status}`);
  }
  return data;
}

export const api = {
  register: (company, email, password) => request("/api/v1/auth/register", { method: "POST", body: { company, email, password } }),
  login: (email, password) => request("/api/v1/auth/login", { method: "POST", body: { email, password } }),
  me: () => request("/api/v1/auth/me"),
  listServices: () => request("/api/v1/booking/services"),
  createService: (service) => request("/api/v1/booking/services", { method: "POST", body: service }),
  listCustomers: () => request("/api/v1/booking/customers"),
  createCustomer: (customer) => request("/api/v1/booking/customers", { method: "POST", body: customer }),
  listAppointments: () => request("/api/v1/booking/appointments"),
  createAppointment: (appointment) => request("/api/v1/booking/appointments", { method: "POST", body: appointment }),
  cancelAppointment: (id) => request(`/api/v1/booking/appointments/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
};

// Turns an error into a translation key (the screens show translated text, not the API's English).
export function errorKey(error) {
  if (!(error instanceof ApiError)) return "error.generic";
  if (error.status === 0) return "error.network";
  if (error.status === 400) return "error.invalid";
  if (error.status === 401) return "error.unauthorized";
  if (error.status === 403) return "error.forbidden";
  if (error.status === 404) return "error.notFound";
  if (error.status === 409) return "error.conflict";
  if (error.status >= 500) return "error.server";
  return "error.generic";
}
