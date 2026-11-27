function saveNote(text) {
  if (!text) {
    alert(t("Write something first."));
    return;
  }
  const item = document.createElement("li");
  item.textContent = text;
  document.getElementById("notes").appendChild(item);
  document.getElementById("status").innerText = t("Note saved.");
}
