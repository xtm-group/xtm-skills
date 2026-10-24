import React from "react";
import { FormattedMessage } from "react-intl";

export default function Header() {
  return (
    <header>
      <h1>
        <FormattedMessage id="app.title" />
      </h1>
      <p className="tagline">Free shipping on every order</p>
      <nav>
        <a href="/">
          <FormattedMessage id="nav.home" />
        </a>
        <a href="/cart">
          <FormattedMessage id="nav.cart" />
        </a>
      </nav>
    </header>
  );
}
