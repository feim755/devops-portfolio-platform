import { useCallback, useState } from "react";
import { api, ApiError, errorKey } from "../api.js";
import { formatDateTime, toIsoWithOffset } from "../format.js";
import { useI18n } from "../i18n.jsx";
import { useLoader } from "./useLoader.js";

export default function AppointmentsPanel({ onSessionExpired }) {
  const { t, lang } = useI18n();
  const loadServices = useCallback(() => api.listServices(), []);
  const loadCustomers = useCallback(() => api.listCustomers(), []);
  const loadAppointments = useCallback(() => api.listAppointments(), []);
  const services = useLoader(loadServices, onSessionExpired);
  const customers = useLoader(loadCustomers, onSessionExpired);
  const appointments = useLoader(loadAppointments, onSessionExpired);

  const [serviceId, setServiceId] = useState("");
  const [customerId, setCustomerId] = useState("");
  const [when, setWhen] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const serviceName = (id) => services.data.find((s) => s.id === id)?.name ?? t("appointments.unknown");
  const customerName = (id) => customers.data.find((c) => c.id === id)?.name ?? t("appointments.unknown");
  const ready = services.status === "ready" && customers.status === "ready";
  const missingData = ready && (services.data.length === 0 || customers.data.length === 0);

  function fail(e) {
    if (e instanceof ApiError && e.status === 401) onSessionExpired();
    else setError(t(errorKey(e)));
  }

  async function submit(event) {
    event.preventDefault();
    setError("");
    const startsAt = toIsoWithOffset(when);
    if (!startsAt) return setError(t("error.time"));
    setBusy(true);
    try {
      await api.createAppointment({ service_id: serviceId, customer_id: customerId, starts_at: startsAt });
      setWhen("");
      appointments.reload();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  async function cancel(id) {
    if (!window.confirm(t("appointments.confirmCancel"))) return;
    setError("");
    try {
      await api.cancelAppointment(id);
      appointments.reload();
    } catch (e) {
      fail(e);
    }
  }

  return (
    <section className="card">
      <h2>{t("appointments.title")}</h2>

      {missingData && <p className="msg warn">{t("appointments.needData")}</p>}
      {ready && !missingData && (
        <form className="row-form" onSubmit={submit}>
          <label>
            {t("appointments.service")}
            <select value={serviceId} onChange={(e) => setServiceId(e.target.value)} required>
              <option value="">{t("appointments.choose")}</option>
              {services.data.map((s) => (
                <option key={s.id} value={s.id}>{s.name}</option>
              ))}
            </select>
          </label>
          <label>
            {t("appointments.customer")}
            <select value={customerId} onChange={(e) => setCustomerId(e.target.value)} required>
              <option value="">{t("appointments.choose")}</option>
              {customers.data.map((c) => (
                <option key={c.id} value={c.id}>{c.name}</option>
              ))}
            </select>
          </label>
          <label>
            {t("appointments.when")}
            <input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} required />
          </label>
          <button type="submit" className="primary" disabled={busy}>{t("appointments.add")}</button>
        </form>
      )}
      {error && <p className="msg error" role="alert">{error}</p>}

      {appointments.status === "loading" && <p className="muted">{t("common.loading")}</p>}
      {appointments.status === "error" && (
        <p className="msg error">{t(appointments.errorKey)} <button type="button" className="link-btn" onClick={appointments.reload}>{t("common.retry")}</button></p>
      )}
      {appointments.status === "ready" && appointments.data.length === 0 && <p className="muted">{t("appointments.empty")}</p>}
      {appointments.status === "ready" && appointments.data.length > 0 && (
        <ul className="list">
          {appointments.data.map((a) => (
            <li key={a.id}>
              <div>
                <strong>{formatDateTime(a.starts_at, lang)}</strong>
                <span>{serviceName(a.service_id)} · {customerName(a.customer_id)}</span>
              </div>
              <div className="actions">
                <span className={`badge ${a.status}`}>{t(`status.${a.status}`)}</span>
                {a.status === "booked" && (
                  <button type="button" className="link-btn" onClick={() => cancel(a.id)}>{t("appointments.cancel")}</button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
