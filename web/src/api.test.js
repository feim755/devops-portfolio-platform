import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, errorKey } from "./api.js";

afterEach(() => vi.unstubAllGlobals());

function stubFetch(status, body) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("api", () => {
  it("sends JSON and returns the answer", async () => {
    const fetchMock = stubFetch(200, { token: "abc" });
    const result = await api.login("a@b.co", "secret-password");
    expect(result.token).toBe("abc");
    const [path, options] = fetchMock.mock.calls[0];
    expect(path).toBe("/api/v1/auth/login");
    expect(options.method).toBe("POST");
    expect(JSON.parse(options.body)).toEqual({ email: "a@b.co", password: "secret-password" });
  });

  it("turns an error answer into an ApiError with the status", async () => {
    stubFetch(409, { error: "this time slot is already booked" });
    await expect(api.createAppointment({})).rejects.toMatchObject({ status: 409 });
  });

  it("reports a network failure as status 0", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("failed")));
    await expect(api.listServices()).rejects.toMatchObject({ status: 0 });
  });

  it("puts the appointment id into the cancel path safely", async () => {
    const fetchMock = stubFetch(200, { status: "cancelled" });
    await api.cancelAppointment("a/b");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/booking/appointments/a%2Fb/cancel");
  });
});

describe("errorKey", () => {
  it("maps statuses to translation keys", () => {
    expect(errorKey(new ApiError(0, "x"))).toBe("error.network");
    expect(errorKey(new ApiError(400, "x"))).toBe("error.invalid");
    expect(errorKey(new ApiError(401, "x"))).toBe("error.unauthorized");
    expect(errorKey(new ApiError(409, "x"))).toBe("error.conflict");
    expect(errorKey(new ApiError(503, "x"))).toBe("error.server");
    expect(errorKey(new Error("x"))).toBe("error.generic");
  });
});
