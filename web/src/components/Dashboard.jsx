import { useState } from "react";
import { useI18n } from "../i18n.jsx";
import ServicesPanel from "./ServicesPanel.jsx";
import CustomersPanel from "./CustomersPanel.jsx";
import AppointmentsPanel from "./AppointmentsPanel.jsx";

const PANELS = [
  { id: "appointments", Component: AppointmentsPanel },
  { id: "services", Component: ServicesPanel },
  { id: "customers", Component: CustomersPanel },
];

export default function Dashboard({ onSessionExpired }) {
  const { t } = useI18n();
  const [active, setActive] = useState("appointments");
  const { Component } = PANELS.find((p) => p.id === active);

  return (
    <div>
      <nav className="tabs" role="tablist">
        {PANELS.map(({ id }) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={active === id}
            className={active === id ? "tab active" : "tab"}
            onClick={() => setActive(id)}
          >
            {t(`nav.${id}`)}
          </button>
        ))}
      </nav>
      <Component onSessionExpired={onSessionExpired} />
    </div>
  );
}
