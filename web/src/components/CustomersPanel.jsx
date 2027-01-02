import { useCallback, useState } from "react";
import { api, ApiError, errorKey } from "../api.js";
import { useI18n } from "../i18n.jsx";
import { useLoader } from "./useLoader.js";

export default function CustomersPanel({ onSessionExpired }) {
  const { t } = useI18n();
  const loader = useCallback(() => api.listCustomers(), []);
  const { status, data, errorKey: loadError, reload } = useLoader(loader, onSessionExpired);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      await api.createCustomer({ name: name.trim(), email: email.trim(), phone: phone.trim() });
      setName("");
      setEmail("");
      setPhone("");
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
      <h2>{t("customers.title")}</h2>
      <form className="row-form" onSubmit={submit}>
        <label>
          {t("customers.name")}
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} required />
        </label>
        <label>
          {t("customers.email")}
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} maxLength={254} />
        </label>
        <label>
          {t("customers.phone")}
          <input type="tel" value={phone} onChange={(e) => setPhone(e.target.value)} maxLength={40} />
        </label>
        <button type="submit" className="primary" disabled={busy}>{t("customers.add")}</button>
      </form>
      {error && <p className="msg error" role="alert">{error}</p>}

      {status === "loading" && <p className="muted">{t("common.loading")}</p>}
      {status === "error" && (
        <p className="msg error">{t(loadError)} <button type="button" className="link-btn" onClick={reload}>{t("common.retry")}</button></p>
      )}
      {status === "ready" && data.length === 0 && <p className="muted">{t("customers.empty")}</p>}
      {status === "ready" && data.length > 0 && (
        <ul className="list">
          {data.map((c) => (
            <li key={c.id}>
              <strong>{c.name}</strong>
              <span>{[c.email, c.phone].filter(Boolean).join(" · ")}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
