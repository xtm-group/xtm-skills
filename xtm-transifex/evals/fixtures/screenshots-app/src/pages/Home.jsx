import React from "react";
import { FormattedMessage } from "react-intl";

const user = { name: "Ana", email: "ana@example.com" };
const unread = 3;

export default function Home() {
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
      <p>Signed in as {user.email}</p>
      <span>{unread}</span>
    </main>
  );
}
