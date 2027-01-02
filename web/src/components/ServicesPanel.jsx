import { useCallback, useState } from "react";
import { api, ApiError, errorKey } from "../api.js";
import { formatPrice, parsePriceToCents } from "../format.js";
import { useI18n } from "../i18n.jsx";
import { useLoader } from "./useLoader.js";

export default function ServicesPanel({ onSessionExpired }) {
  const { t, lang } = useI18n();
  const loader = useCallback(() => api.listServices(), []);
  const { status, data, errorKey: loadError, reload } = useLoader(loader, onSessionExpired);
  const [name, setName] = useState("");
  const [duration, setDuration] = useState("30");
  const [price, setPrice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError("");
    const minutes = Number(duration);
    const cents = parsePriceToCents(price);
    if (!Number.isInteger(minutes) || minutes < 5 || minutes > 480) return setError(t("error.duration"));
    if (cents === null) return setError(t("error.price"));
    setBusy(true);
    try {
      await api.createService({ name: name.trim(), duration_min: minutes, price_cents: cents });
      setName("");
      setPrice("");
      reload();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired();
      else setError(t(errorKey(e)));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card">
      <h2>{t("services.title")}</h2>
      <form className="row-form" onSubmit={submit}>
        <label>
          {t("services.name")}
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} required />
        </label>
        <label>
          {t("services.duration")}
          <input type="number" min="5" max="480" step="5" value={duration} onChange={(e) => setDuration(e.target.value)} required />
        </label>
        <label>
          {t("services.price")}
          <input inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} placeholder="12.50" required />
        </label>
        <button type="submit" className="primary" disabled={busy}>{t("services.add")}</button>
      </form>
      {error && <p className="msg error" role="alert">{error}</p>}

      {status === "loading" && <p className="muted">{t("common.loading")}</p>}
      {status === "error" && (
        <p className="msg error">{t(loadError)} <button type="button" className="link-btn" onClick={reload}>{t("common.retry")}</button></p>
      )}
      {status === "ready" && data.length === 0 && <p className="muted">{t("services.empty")}</p>}
      {status === "ready" && data.length > 0 && (
        <ul className="list">
          {data.map((s) => (
            <li key={s.id}>
              <strong>{s.name}</strong>
              <span>{t("services.minutes", { n: s.duration_min })} · {formatPrice(s.price_cents, lang)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
