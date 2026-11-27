const tx = Transifex.tx;
const t = Transifex.t;
// The token is a global that the developer sets in a script that is not committed.
tx.init({ token: window.TRANSIFEX_TOKEN });

document.title = t("My Notes");
document.getElementById("heading").textContent = t("Your notes");
document.getElementById("save").textContent = t("Save note");
