import React from "react";
import { FormattedMessage } from "react-intl";
import Header from "./components/Header";
import Checkout from "./pages/Checkout";

export default function App({ user, cart }) {
  return (
    <main>
      <Header />
      <h2>
        <FormattedMessage id="greeting" values={{ name: user.name }} />
      </h2>
      <Checkout cart={cart} />
    </main>
  );
}
