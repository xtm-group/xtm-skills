import React from "react";
import { FormattedMessage, useIntl } from "react-intl";

export default function SignupForm() {
  const intl = useIntl();
  return (
    <form>
      <h1>
        <FormattedMessage id="signup.title" />
      </h1>
      <label>
        <FormattedMessage id="signup.email" />
        <input
          type="email"
          autoComplete="email"
        />
      </label>
      <label>
        <input type="text" placeholder={intl.formatMessage({ id: "signup.username" }).slice(0, 20)} />
      </label>
      <button type="submit">
        <FormattedMessage id="signup.submit" />
      </button>
      <p>
        <FormattedMessage id="signup.terms" />
      </p>
    </form>
  );
}
