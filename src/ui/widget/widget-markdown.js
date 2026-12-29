function escaparHtml(texto) {
  return texto
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function renderizarMarkdownSeguro(texto) {
  const escapado = escaparHtml(texto || "");
  const comLinks = escapado.replace(
    /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>',
  );
  const comNegrito = comLinks.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  const linhas = comNegrito.split("\n");
  let html = "";
  let emLista = false;

  for (const linha of linhas) {
    const mHeading = linha.match(/^\s*#{1,4}\s+(.+)$/);
    const mLista = linha.match(/^\s*[-*]\s+(.+)$/);
    if (mHeading) {
      if (emLista) {
        html += "</ul>";
        emLista = false;
      }
      html += `<h4>${mHeading[1]}</h4>`;
    } else if (mLista) {
      if (!emLista) {
        html += "<ul>";
        emLista = true;
      }
      html += `<li>${mLista[1]}</li>`;
    } else {
      if (emLista) {
        html += "</ul>";
        emLista = false;
      }
      if (linha.trim()) {
        html += `<p>${linha}</p>`;
      }
    }
  }
  if (emLista) {
    html += "</ul>";
  }
  return html || "<p></p>";
}
