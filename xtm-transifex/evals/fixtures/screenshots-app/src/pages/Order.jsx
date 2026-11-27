import React from "react";
import { FormattedMessage } from "react-intl";
import { useParams } from "react-router-dom";

export default function Order() {
  const { id } = useParams();
  return (
    <section>
      <h2>
        <FormattedMessage id="checkout.title" />
      </h2>
      <p>Order #{id}</p>
    </section>
  );
}
