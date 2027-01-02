import { useState } from "react";
import { api, errorKey } from "../api.js";
import { MIN_PASSWORD_LENGTH } from "../format.js";
import { useI18n } from "../i18n.jsx";

export default function AuthPage({ onLoggedIn, notice }) {
  const { t } = useI18n();
  const [mode, setMode] = useState("login");
  const [company, setCompany] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setInfo("");
    try {
      if (mode === "register") {
        await api.register(company.trim(), email.trim(), password);
        setMode("login");
        setPassword("");
        setInfo(t("auth.registered"));
      } else {
        const result = await api.login(email.trim(), password);
        onLoggedIn(result.token);
      }
    } catch (e) {
      setError(t(errorKey(e)));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card narrow">
      <h1>{t("app.name")}</h1>
      <p className="muted">{t("app.tagline")}</p>

      <div className="tabs" role="tablist">
        {["login", "register"].map((m) => (
          <button
            key={m}
            type="button"
            role="tab"
            aria-selected={mode === m}
            className={mode === m ? "tab active" : "tab"}
            onClick={() => {
              setMode(m);
              setError("");
              setInfo("");
            }}
          >
            {t(`auth.${m}`)}
          </button>
        ))}
      </div>

      {notice && <p className="msg warn">{notice}</p>}
      {info && <p className="msg ok">{info}</p>}
      {error && <p className="msg error" role="alert">{error}</p>}

      <form onSubmit={submit}>
        {mode === "register" && (
          <label>
            {t("auth.company")}
            <input value={company} onChange={(e) => setCompany(e.target.value)} maxLength={120} required autoComplete="organization" />
          </label>
        )}
        <label>
          {t("auth.email")}
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} maxLength={254} required autoComplete="email" />
        </label>
        <label>
          {t("auth.password")}
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            minLength={mode === "register" ? MIN_PASSWORD_LENGTH : undefined}
            required
            autoComplete={mode === "register" ? "new-password" : "current-password"}
          />
          {mode === "register" && <small className="muted">{t("auth.passwordHint", { min: MIN_PASSWORD_LENGTH })}</small>}
        </label>
        <button type="submit" className="primary" disabled={busy}>
          {mode === "register" ? t("auth.submitRegister") : t("auth.submitLogin")}
        </button>
      </form>
    </section>
  );
}
