export function SignupForm({ onSubmit }) {
  return (
    <form onSubmit={onSubmit}>
      <h2>Create your account</h2>
      <input name="email" type="email" placeholder="Email address" />
      <img src="/logo.svg" alt="Company logo" />
      <button type="submit" title="Send the form">Sign up</button>
    </form>
  );
}
