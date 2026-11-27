import React from "react";
import { createRoot } from "react-dom/client";
import { IntlProvider } from "react-intl";
import App from "./App";
import en from "./locales/en.json";

createRoot(document.getElementById("root")).render(
  <IntlProvider locale="en" messages={en}>
    <App />
  </IntlProvider>
);
