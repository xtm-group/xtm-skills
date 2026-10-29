import React from "react";
import { FormattedMessage } from "react-intl";

export default function Checkout({ cart }) {
  if (cart.items.length === 0) {
    return <FormattedMessage id="cart.empty" />;
  }
  return (
    <section>
      <h2>
        <FormattedMessage id="checkout.title" />
      </h2>
      <FormattedMessage id="cart.items" values={{ count: cart.items.length }} />
      <input type="text" name="coupon" placeholder="Enter a coupon code" />
      <button type="submit">
        <FormattedMessage id="checkout.submit" />
      </button>
    </section>
  );
}
