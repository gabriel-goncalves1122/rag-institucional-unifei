(() => {
  const scriptAtual = document.currentScript;
  const origemScript = scriptAtual?.src ? new URL(scriptAtual.src).origin : window.location.origin;

  const SUGESTOES_INICIAIS = [
    "Como funciona o Seriado?",
    "Qual a nota de corte de Ciência da Computação em Itajubá?",
    "Como funciona o Restaurante Universitário?",
    "Como faço cadastro no SIGAA?",
  ];

  /*__PRG_WIDGET_MARKDOWN__*/

  class PrgChatWidget extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      this.aberto = false;
      this.carregando = false;
      this.mensagens = [];
      this.apiBase = this.getAttribute("api-url") || scriptAtual?.getAttribute("data-api-url") || origemScript;
    }

    connectedCallback() {
      this._render();
    }

    _toggle() {
      this.aberto = !this.aberto;
      const painel = this.shadowRoot.querySelector(".painel");
      const launcher = this.shadowRoot.querySelector(".launcher");
      painel.classList.toggle("aberto", this.aberto);
      launcher.setAttribute("aria-expanded", String(this.aberto));
      if (this.aberto) {
        setTimeout(() => this.shadowRoot.querySelector(".campo")?.focus(), 80);
      }
    }

    _limpar() {
      if (this.carregando) return;
      this.mensagens = [];
      this._atualizarMensagens();
    }

    async _enviar(textoOpcional) {
      if (this.carregando) return;
      const campo = this.shadowRoot.querySelector(".campo");
      const pergunta = (textoOpcional ?? campo.value).trim();
      if (!pergunta) return;
      if (!textoOpcional) campo.value = "";

      const historico = this.mensagens.slice(-6).map((m) => ({ role: m.role, content: m.content }));
      this.mensagens.push({ role: "user", content: pergunta, fontes: [] });
      const msgBot = { role: "assistant", content: "", fontes: [], carregando: true };
      this.mensagens.push(msgBot);

      this.carregando = true;
      this._atualizarEstadoBotao();
      this._atualizarMensagens();

      try {
        const resp = await fetch(`${this.apiBase.replace(/\/$/, "")}/chat/stream`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pergunta, historico }),
        });

        if (!resp.ok) {
          let detalhe = "Não foi possível consultar o assistente no momento.";
          try {
            const errJson = await resp.json();
            if (errJson?.erro) detalhe = errJson.erro;
          } catch {}
          msgBot.content = detalhe;
          msgBot.carregando = false;
          this._atualizarMensagens();
          return;
        }

        const reader = resp.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let buffer = "";

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const linhas = buffer.split("\n");
          buffer = linhas.pop() || "";

          for (const linha of linhas) {
            if (!linha.trim()) continue;
            const evento = JSON.parse(linha);
            if (evento.token) {
              msgBot.carregando = false;
              msgBot.content += evento.token;
              this._atualizarUltimaBolha(msgBot);
            }
            if (evento.done) {
              msgBot.carregando = false;
              msgBot.fontes = Array.isArray(evento.fontes) ? evento.fontes : [];
              this._atualizarMensagens();
            }
            if (evento.erro) {
              msgBot.carregando = false;
              msgBot.content = evento.erro;
              this._atualizarMensagens();
            }
          }
        }
      } catch {
        msgBot.carregando = false;
        msgBot.content = "Falha de conexão com o assistente da PRG. Tente novamente em instantes.";
        this._atualizarMensagens();
      } finally {
        if (msgBot.carregando) {
          msgBot.carregando = false;
          if (!msgBot.content) {
            msgBot.content = "Não foi possível concluir a resposta. Tente novamente.";
          }
          this._atualizarMensagens();
        }
        this.carregando = false;
        this._atualizarEstadoBotao();
      }
    }

    _atualizarEstadoBotao() {
      const btn = this.shadowRoot.querySelector(".enviar");
      const campo = this.shadowRoot.querySelector(".campo");
      if (btn) btn.disabled = this.carregando;
      if (campo) campo.disabled = this.carregando;
    }

    _atualizarUltimaBolha(msgBot) {
      const lista = this.shadowRoot.querySelector(".mensagens");
      const ultima = lista?.querySelector(".msg.assistant:last-child .bolha");
      if (ultima) {
        ultima.innerHTML = renderizarMarkdownSeguro(msgBot.content);
        lista.scrollTop = lista.scrollHeight;
      }
    }

    _atualizarMensagens() {
      const lista = this.shadowRoot.querySelector(".mensagens");
      if (!lista) return;

      if (!this.mensagens.length) {
        lista.innerHTML = `
          <div class="boas-vindas">
            <p><strong>Olá! Sou o Assistente Virtual da PRG/UNIFEI.</strong></p>
            <p>Tire dúvidas sobre ingresso (SISU, Vestibular, Seriado), matrícula, SIGAA, normas, estágios e serviços.</p>
            <div class="chips">
              ${SUGESTOES_INICIAIS.map((s) => `<button type="button" class="chip" data-q="${escaparHtml(s)}">${escaparHtml(s)}</button>`).join("")}
            </div>
          </div>`;
        lista.querySelectorAll(".chip").forEach((el) => {
          el.addEventListener("click", () => this._enviar(el.getAttribute("data-q")));
        });
        return;
      }

      lista.innerHTML = this.mensagens
        .map((m) => {
          const corpo = m.carregando
            ? '<span class="digitando">Consultando fontes oficiais...</span>'
            : renderizarMarkdownSeguro(m.content);
          const fontesHtml =
            m.fontes && m.fontes.length
              ? `<details class="fontes"><summary>Fontes oficiais (${m.fontes.length})</summary><ul>${m.fontes
                  .map((u) => `<li><a href="${escaparHtml(u)}" target="_blank" rel="noopener noreferrer">${escaparHtml(u)}</a></li>`)
                  .join("")}</ul></details>`
              : "";
          return `<div class="msg ${m.role}"><div class="bolha">${corpo}</div>${fontesHtml}</div>`;
        })
        .join("");

      lista.scrollTop = lista.scrollHeight;
    }

    _render() {
      this.shadowRoot.innerHTML = `
        <style>
/*__PRG_WIDGET_CSS__*/
        </style>
        <section class="painel" aria-label="Assistente Virtual PRG UNIFEI">
          <header class="topo">
            <div>
              <h2>🎓 Assistente Virtual PRG</h2>
              <small>Pró-Reitoria de Graduação • UNIFEI</small>
            </div>
            <div class="acoes">
              <button type="button" class="limpar" title="Nova conversa">Limpar</button>
              <button type="button" class="fechar" title="Fechar">✕</button>
            </div>
          </header>
          <div class="mensagens"></div>
          <form class="rodape">
            <input class="campo" type="text" maxlength="500" placeholder="Digite sua dúvida sobre a UNIFEI..." />
            <button class="enviar" type="submit">Enviar</button>
          </form>
        </section>
        <button type="button" class="launcher" aria-expanded="false">🎓 Dúvidas PRG</button>
      `;

      this.shadowRoot.querySelector(".launcher").addEventListener("click", () => this._toggle());
      this.shadowRoot.querySelector(".fechar").addEventListener("click", () => this._toggle());
      this.shadowRoot.querySelector(".limpar").addEventListener("click", () => this._limpar());
      this.shadowRoot.querySelector(".rodape").addEventListener("submit", (e) => {
        e.preventDefault();
        this._enviar();
      });
      this._atualizarMensagens();
    }
  }

  if (!customElements.get("prg-chat-widget")) {
    customElements.define("prg-chat-widget", PrgChatWidget);
  }
  if (!document.querySelector("prg-chat-widget")) {
    const montar = () => {
      if (!document.querySelector("prg-chat-widget")) {
        document.body.appendChild(document.createElement("prg-chat-widget"));
      }
    };
    if (document.body) montar();
    else document.addEventListener("DOMContentLoaded", montar);
  }
})();
