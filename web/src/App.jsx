import { useCallback, useEffect, useState } from "react";
import { api, getToken, setToken } from "./api.js";
import { useI18n } from "./i18n.jsx";
import { LANGUAGES } from "./messages.js";
import AuthPage from "./components/AuthPage.jsx";
import Dashboard from "./components/Dashboard.jsx";

function LanguageSwitch() {
  const { lang, setLang, t } = useI18n();
  return (
    <div className="lang" role="group" aria-label="Language">
      {LANGUAGES.map((code) => (
        <button
          key={code}
          type="button"
          className={code === lang ? "lang-btn active" : "lang-btn"}
          aria-pressed={code === lang}
          onClick={() => setLang(code)}
        >
          {t(`lang.${code}`)}
        </button>
      ))}
    </div>
  );
}

export default function App() {
  const { t } = useI18n();
  // "checking": there is a saved token and we ask the server whether it is still good.
  const [session, setSession] = useState(getToken() ? "checking" : "out");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (session !== "checking") return;
    api.me().then(
      () => setSession("in"),
      () => {
        setToken(null);
        setSession("out");
      },
    );
  }, [session]);

  const logIn = useCallback((token) => {
    setToken(token);
    setNotice("");
    setSession("in");
  }, []);

  const logOut = useCallback((message = "") => {
    setToken(null);
    setNotice(message);
    setSession("out");
  }, []);

  return (
    <div className="shell">
      <header className="topbar">
        <span className="brand">{t("app.name")}</span>
        <div className="topbar-right">
          <LanguageSwitch />
          {session === "in" && (
            <button type="button" className="link-btn" onClick={() => logOut()}>
              {t("nav.logout")}
            </button>
          )}
        </div>
      </header>
      <main className="content">
        {session === "checking" && <p className="muted">{t("common.loading")}</p>}
        {session === "out" && <AuthPage onLoggedIn={logIn} notice={notice} />}
        {session === "in" && <Dashboard onSessionExpired={() => logOut(t("auth.sessionExpired"))} />}
      </main>
      <footer className="footer">{t("footer.note")}</footer>
    </div>
  );
}
