function saveNote(text) {
  if (!text) {
    alert("Write something first.");
    return;
  }
  const item = document.createElement("li");
  item.textContent = text;
  document.getElementById("notes").appendChild(item);
  document.getElementById("status").innerText = "Note saved.";
}
