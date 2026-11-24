import React from "react";
import { FormattedMessage, useIntl } from "react-intl";
import { Tooltip } from "@mui/material";

const user = { name: "Ana", email: "ana@example.com" };
const unread = 3;

export default function Home() {
  const intl = useIntl();
  return (
    <main>
      <h1>
        <FormattedMessage id="app.title" />
      </h1>
      <nav>
        <a href="/">
          <FormattedMessage id="nav.home" />
        </a>
      </nav>
      <h2>
        <FormattedMessage id="greeting" values={{ name: user.name }} />
      </h2>
      <p>Welcome back</p>
      <Tooltip title={intl.formatMessage({ id: "review.human.tooltip" })}>
        <span className="chip">
          <FormattedMessage id="review.human.label" />
        </span>
      </Tooltip>
      <p>Signed in as {user.email}</p>
      <span>{unread}</span>
    </main>
  );
}
