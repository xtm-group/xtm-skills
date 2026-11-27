import { SignupForm } from "./components/SignupForm.jsx";

export function App() {
  return <SignupForm onSubmit={(event) => event.preventDefault()} />;
}
