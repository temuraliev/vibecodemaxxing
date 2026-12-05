/* Vibecode Radar Web UI */
(() => {
  const CATEGORY_LABELS = {
    ai_agents: "AI & Агенты",
    frontend_ts: "TS / Frontend",
    oss_community: "GitHub & OSS",
  };

  const state = {
    activeTab: "digests",
    digests: [],
    selectedDigest: null,
    digestFilter: "all",
    digestQuery: "",
    liveMode: "daily",
    liveCategory: "all",
    liveQuery: "",
    liveItems: [],
    liveVisibleItems: [],
    liveErrors: [],
    liveLoading: false,
    sources: null,
    sourceCatFilter: "all",
    sourceQuery: "",
    status: null,
    confirmCallback: null,
    digestActions: [],
    chatItem: null,
    chatPreset: "evaluate",
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(raw) {
    try {
      const u = new URL(String(raw || ""));
      if (u.protocol === "http:" || u.protocol === "https:") {
        return u.href;
      }
    } catch (_) {
      // ignore invalid url
    }
    return "#";
  }

  function showToast(message) {
    const el = $("#toast");
    el.textContent = message;
    el.hidden = false;
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => {
      el.hidden = true;
    }, 2600);
  }

  function openConfirm(title, message, onConfirm) {
    $("#confirm-title").textContent = title;
    $("#confirm-message").textContent = message;
    state.confirmCallback = onConfirm;
    $("#confirm-dialog").showModal();
  }

  async function api(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || `HTTP ${resp.status}`);
    }
    return data;
  }

  function formatInlineMarkdown(escapedText) {
    let html = escapedText;
    // Links: [text](url)
    html = html.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
      return `<a href="${safeUrl(url)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    });
    // Highlight verdict & harness badges
    html = html.replace(/`\[🟢 Внедрить \/ попробовать\]`/g, '<span class="badge badge-go">🟢 Внедрить / попробовать</span>');
    html = html.replace(/`\[🟡 Взять на заметку\]`/g, '<span class="badge badge-watch">🟡 Взять на заметку</span>');
    html = html.replace(/`\[⚪ Для кругозора\]`/g, '<span class="badge badge-info">⚪ Для кругозора</span>');
    html = html.replace(/`\[⚡ Проверить для harness\]`/g, '<span class="badge badge-accent">⚡ Проверить для harness</span>');
    // Inline code
    html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
    // Bold
    html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    return html;
  }

  function stripInlineMarkdown(text) {
    return String(text || "")
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, "$1")
      .replace(/`\[(?:🟢|🟡|⚪|⚡)[^\]]*\]`/g, "")
      .replace(/`([^`]+)`/g, "$1")
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .replace(/\s+/g, " ")
      .trim();
  }

  function extractDigestItemMeta(rawItemLines, section) {
    const joined = rawItemLines.join(" ");
    const linkMatch = /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/.exec(joined);
    const verdictMatch = /`(\[(?:🟢|🟡|⚪)[^\]]+\])`/.exec(joined);
    const firstLinePlain = stripInlineMarkdown(rawItemLines[0] || "");
    const title = linkMatch ? stripInlineMarkdown(linkMatch[1]) : firstLinePlain.slice(0, 120);
    const url = linkMatch ? linkMatch[2] : "";
    const verdict = verdictMatch ? verdictMatch[1].replace(/^\[|\]$/g, "") : "";

    let howToApply = "";
    let payoff = "";
    const summaryParts = [];
    for (let idx = 1; idx < rawItemLines.length; idx += 1) {
      const plain = stripInlineMarkdown(rawItemLines[idx]);
      if (!plain) continue;
      if (plain.startsWith("Как применить:")) {
        howToApply = plain.replace(/^Как применить:\s*/, "");
      } else if (plain.startsWith("Что даст:")) {
        payoff = plain.replace(/^Что даст:\s*/, "");
      } else {
        summaryParts.push(plain);
      }
    }
    return {
      title,
      url,
      verdict,
      section: stripInlineMarkdown(section || ""),
      summary: summaryParts.join(" ") || firstLinePlain,
      howToApply,
      payoff,
    };
  }

  function buildTaskPrompt(item, preset) {
    const lines = [
      `Проанализируй материал из нашего Vibecode Tech Radar с опорой на профиль разработчика (\`~/Documents/Vibecodemaxxing/radar/profile.md\`) и текущий харнесс (\`~/Documents/Vibecodemaxxing/plugins/vibecode-harness\`).`,
      "",
      "## Источник",
      `- **Тема:** ${item.title || "Без названия"}`,
    ];
    if (item.url) lines.push(`- **Ссылка:** ${item.url}`);
    if (item.section) lines.push(`- **Раздел:** ${item.section}`);
    if (item.verdict) lines.push(`- **Предварительный вердикт:** ${item.verdict}`);
    if (item.summary) lines.push(`- **Суть:** ${item.summary}`);
    if (item.howToApply) lines.push(`- **Идея применения из дайджеста:** ${item.howToApply}`);
    if (item.payoff) lines.push(`- **Ожидаемая польза:** ${item.payoff}`);

    lines.push("", "## Задача");
    if (preset === "harness") {
      lines.push(
        "1. Изучи первоисточник по ссылке (README, документацию, релиз-ноты — не гадай по памяти).",
        "2. Сверься с текущими скиллами, агентами, хуками и `rules/AGENTS.md` в `~/Documents/Vibecodemaxxing/plugins/vibecode-harness` (чтобы не дублировать существующее и не раздувать контекст).",
        "3. Выдай чёткий минимальный план изменений (какие именно файлы/строки стоит обновить или добавить и как проверить через `scripts/test-hooks.sh`).",
        "4. НЕ вноси правки в файлы до моего подтверждения — сначала покажи план, пользу и компромиссы."
      );
    } else if (preset === "project") {
      lines.push(
        "1. Изучи первоисточник по ссылке (официальные доки / примеры / код).",
        "2. Вытащи конкретные рабочие паттерны, настройки или чеклист, которые можно применить в наших веб-проектах на TypeScript + Next.js (App Router) + React + Tailwind CSS.",
        "3. Предложи минимальный практичный план внедрения без лишних абстракций и усложнений.",
        "4. Укажи, какую реальную выгоду (скорость, качество UI, надёжность, DX) это даст на практике."
      );
    } else {
      lines.push(
        "1. Изучи первоисточник по ссылке (официальную страницу, репозиторий или релиз-ноты — опирайся только на проверенные факты).",
        "2. Сопоставь с нашим текущим стеком и `vibecode-harness`: пересекается ли с тем, что у нас уже есть, или закрывает реальный пробел?",
        "3. Дай честный вердикт: **внедрять сейчас / забрать точечно / пропустить** — с конкретной выгодой и трудозатратами.",
        "4. Если стоит действовать дальше — предложи 1–2 конкретных следующих шага, но файлы пока не редактируй."
      );
    }

    lines.push(
      "",
      "## Правила",
      "- Отвечай на русском, кратко и по делу.",
      "- Evidence-First: не додумывай детали API/репозитория, которые не прочитал вживую.",
      "- Simplicity First: никакого раздувания контекста и лишних обёрток."
    );
    return lines.join("\n");
  }

  function defaultPresetForItem(item) {
    const sec = (item.section || "").toLowerCase();
    const text = `${item.title || ""} ${item.howToApply || ""} ${item.summary || ""}`.toLowerCase();
    if (
      sec.includes("vibecode-harness") ||
      ((item.verdict || "").startsWith("🟢") &&
        (text.includes("harness") || text.includes("skill") || text.includes("design.md") || text.includes("frontend-design")))
    ) {
      return "harness";
    }
    return "evaluate";
  }

  function openChatDialog(item) {
    state.chatItem = item;
    const preset = defaultPresetForItem(item);
    state.chatPreset = preset;
    $$("[data-chat-preset]").forEach((b) => b.classList.toggle("is-active", b.dataset.chatPreset === preset));
    const cleanTitle = (item.title || "Задача из радара").replace(/\s+/g, " ").trim();
    $("#chat-title").value = `Radar: ${cleanTitle}`.slice(0, 90);
    $("#chat-prompt").value = buildTaskPrompt(item, preset);
    const statusEl = $("#chat-status");
    statusEl.hidden = true;
    statusEl.textContent = "";
    $("#chat-submit-btn").disabled = false;
    $("#chat-dialog").showModal();
  }

  function renderMarkdown(mdText) {
    state.digestActions = [];
    const lines = String(mdText || "").split(/\r?\n/);
    const out = [];
    let listType = null;
    let currentSection = "";
    let currentItemLines = null;

    const flushListItem = () => {
      if (!currentItemLines) return;
      const meta = extractDigestItemMeta(currentItemLines, currentSection);
      const idx = state.digestActions.length;
      state.digestActions.push(meta);
      const bodyHtml = currentItemLines.map((l) => formatInlineMarkdown(escapeHtml(l))).join("<br>");
      out.push(
        `<li>${bodyHtml}<div class="item-actions"><button type="button" class="btn btn-ghost btn-sm js-send-digest-item" data-idx="${idx}">В чат Antigravity →</button></div></li>`
      );
      currentItemLines = null;
    };

    const closeList = () => {
      flushListItem();
      if (listType) {
        out.push(listType === "ol" ? "</ol>" : "</ul>");
        listType = null;
      }
    };

    for (const rawLine of lines) {
      const line = rawLine.trimEnd();
      const trimmed = line.trim();

      if (!trimmed) {
        closeList();
        continue;
      }

      const headingMatch = /^(#{1,4})\s+(.+)$/.exec(trimmed);
      if (headingMatch) {
        closeList();
        const level = headingMatch[1].length;
        if (level === 2) currentSection = headingMatch[2];
        out.push(`<h${level}>${formatInlineMarkdown(escapeHtml(headingMatch[2]))}</h${level}>`);
        continue;
      }

      const olMatch = /^\d+\.\s+(.+)$/.exec(trimmed);
      if (olMatch) {
        flushListItem();
        if (listType !== "ol") {
          closeList();
          out.push("<ol>");
          listType = "ol";
        }
        currentItemLines = [olMatch[1]];
        continue;
      }

      const ulMatch = /^[-*]\s+(.+)$/.exec(trimmed);
      if (ulMatch) {
        flushListItem();
        if (listType !== "ul") {
          closeList();
          out.push("<ul>");
          listType = "ul";
        }
        currentItemLines = [ulMatch[1]];
        continue;
      }

      // Indented continuation inside list item
      if (listType && currentItemLines && /^\s{2,}/.test(line)) {
        currentItemLines.push(trimmed);
        continue;
      }

      closeList();
      out.push(`<p>${formatInlineMarkdown(escapeHtml(trimmed))}</p>`);
    }

    closeList();
    return `<div class="markdown-body">${out.join("\n")}</div>`;
  }

  function renderStatus() {
    if (!state.status) return;
    const { active_feeds, total_feeds, digest_count, seen_daily, seen_weekly } = state.status;
    $("#status-pill").textContent = `${active_feeds}/${total_feeds} фидов · ${digest_count} дайджест.`;
    $("#seen-stats").textContent = `Запомнено URL — Daily: ${seen_daily}, Weekly: ${seen_weekly}`;
  }

  function renderDigests() {
    const q = state.digestQuery.trim().toLowerCase();
    const filtered = state.digests.filter((d) => {
      if (state.digestFilter !== "all" && d.type !== state.digestFilter) return false;
      if (q && !d.title.toLowerCase().includes(q) && !d.content.toLowerCase().includes(q)) return false;
      return true;
    });

    const listEl = $("#digest-list");
    if (!filtered.length) {
      listEl.innerHTML = `<div class="empty-state">Нет сохранённых дайджестов.</div>`;
      $("#digest-reader").innerHTML = `<div class="empty-state">Выберите или сгенерируйте первый дайджест во вкладке «Живая лента».</div>`;
      return;
    }

    if (!state.selectedDigest || !filtered.some((d) => d.filename === state.selectedDigest)) {
      state.selectedDigest = filtered[0].filename;
    }

    listEl.innerHTML = filtered
      .map((d) => {
        const active = d.filename === state.selectedDigest ? "is-active" : "";
        const label = d.type === "weekly" ? "Weekly" : "Daily";
        return `
          <button type="button" class="digest-item ${active}" data-filename="${escapeHtml(d.filename)}" role="option" aria-selected="${active ? "true" : "false"}">
            <span class="digest-item-meta">
              <span>${escapeHtml(d.date)}</span>
              <span class="badge">${label}</span>
            </span>
            <span>${escapeHtml(d.title)}</span>
          </button>
        `;
      })
      .join("");

    const current = filtered.find((d) => d.filename === state.selectedDigest) || filtered[0];
    $("#digest-reader").innerHTML = renderMarkdown(current.content);
  }

  function renderLiveFeed() {
    const errorsEl = $("#live-errors");
    if (state.liveErrors.length) {
      errorsEl.hidden = false;
      errorsEl.innerHTML =
        `<strong>Часть источников не ответила:</strong> ` +
        state.liveErrors.map((e) => `${escapeHtml(e.source)} (${escapeHtml(e.error)})`).join("; ");
    } else {
      errorsEl.hidden = true;
      errorsEl.textContent = "";
    }

    const listEl = $("#live-list");
    if (state.liveLoading) {
      listEl.innerHTML = `<div class="empty-state">Опрашиваем первоисточники… обычно это занимает 3–5 секунд.</div>`;
      return;
    }

    const q = state.liveQuery.trim().toLowerCase();
    const items = state.liveItems.filter((it) => {
      if (state.liveCategory !== "all" && it.category !== state.liveCategory) return false;
      if (q) {
        const hay = `${it.title} ${it.source_name} ${it.snippet}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (!state.liveItems.length) {
      listEl.innerHTML = `<div class="empty-state">Лента ещё не загружена. Нажмите «Обновить ленту» выше.</div>`;
      return;
    }
    if (!items.length) {
      listEl.innerHTML = `<div class="empty-state">Нет записей по выбранному фильтру.</div>`;
      return;
    }

    state.liveVisibleItems = items;
    listEl.innerHTML = items
      .map((it, idx) => {
        const cat = CATEGORY_LABELS[it.category] || it.category;
        const dateStr = it.published_at ? new Date(it.published_at).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" }) : "";
        const scoreBadge = it.score !== null && it.score !== undefined ? `<span class="badge badge-accent">★ ${escapeHtml(it.score)}</span>` : "";
        return `
          <article class="feed-card">
            <div class="feed-card-top">
              <span class="badge">${escapeHtml(it.source_name)}</span>
              <span class="badge">${escapeHtml(cat)}</span>
              ${scoreBadge}
              ${dateStr ? `<span>${escapeHtml(dateStr)}</span>` : ""}
            </div>
            <div class="feed-card-title">
              <a href="${safeUrl(it.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(it.title)}</a>
            </div>
            ${it.snippet ? `<p class="feed-card-snippet">${escapeHtml(it.snippet)}</p>` : ""}
            <div class="item-actions">
              <button type="button" class="btn btn-ghost btn-sm js-send-live-item" data-idx="${idx}">В чат Antigravity →</button>
            </div>
          </article>
        `;
      })
      .join("");
  }

  async function saveSources(toastMessage = "Источники сохранены") {
    const res = await api("/api/sources", {
      method: "PUT",
      body: JSON.stringify(state.sources),
    });
    state.sources = res.sources;
    renderSources();
    await refreshStatus();
    showToast(toastMessage);
  }

  function renderSources() {
    if (!state.sources) return;
    const feeds = state.sources.rss_feeds || [];
    const activeCount = feeds.filter((f) => f.enabled !== false).length;
    $("#rss-count-label").textContent = `Активно ${activeCount} из ${feeds.length}`;

    const q = state.sourceQuery.trim().toLowerCase();
    const filteredFeeds = feeds.filter((f) => {
      if (state.sourceCatFilter !== "all" && f.category !== state.sourceCatFilter) return false;
      if (q && !`${f.name} ${f.url} ${f.id}`.toLowerCase().includes(q)) return false;
      return true;
    });

    const rssEl = $("#rss-list");
    if (!filteredFeeds.length) {
      rssEl.innerHTML = `<div class="empty-state">Фиды не найдены.</div>`;
    } else {
      rssEl.innerHTML = filteredFeeds
        .map((f) => {
          const disabledClass = f.enabled === false ? "is-disabled" : "";
          return `
            <div class="rss-row ${disabledClass}" data-feed-id="${escapeHtml(f.id)}">
              <label class="switch" title="Включить или отключить фид">
                <input type="checkbox" class="js-feed-toggle" ${f.enabled !== false ? "checked" : ""} />
              </label>
              <div class="rss-info">
                <span class="rss-name">${escapeHtml(f.name)}</span>
                <a class="rss-url" href="${safeUrl(f.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(f.url)}</a>
              </div>
              <select class="input js-feed-cat" aria-label="Категория ${escapeHtml(f.name)}">
                <option value="ai_agents" ${f.category === "ai_agents" ? "selected" : ""}>AI &amp; Агенты</option>
                <option value="frontend_ts" ${f.category === "frontend_ts" ? "selected" : ""}>TS / Frontend</option>
                <option value="oss_community" ${f.category === "oss_community" ? "selected" : ""}>GitHub &amp; OSS</option>
              </select>
              <input type="number" class="input js-feed-max" min="1" max="50" value="${Number(f.max_items || 10)}" aria-label="Лимит записей" />
              <button type="button" class="btn btn-danger btn-sm js-feed-delete">Удалить</button>
            </div>
          `;
        })
        .join("");
    }

    // Special sources
    const ag = state.sources.antigravity_changelog || {};
    const hn = state.sources.hacker_news || {};
    const lob = state.sources.lobsters || {};
    const gh = state.sources.github_trending || {};

    $("#special-sources-body").innerHTML = `
      <div class="special-row">
        <div>
          <strong>Antigravity Changelog</strong>
          <div class="muted-text">Официальный список релизов Antigravity</div>
        </div>
        <label class="switch">
          <input type="checkbox" id="sp-ag-enabled" ${ag.enabled ? "checked" : ""} />
        </label>
      </div>

      <div class="special-row">
        <div>
          <strong>Hacker News</strong>
          <div class="muted-text">Порог очков (min_points)</div>
        </div>
        <div class="special-controls">
          <input type="number" id="sp-hn-points" class="input input-num" min="10" value="${Number(hn.min_points || 120)}" aria-label="Минимум очков HN" />
          <label class="switch">
            <input type="checkbox" id="sp-hn-enabled" ${hn.enabled ? "checked" : ""} />
          </label>
        </div>
      </div>

      <div class="special-row">
        <div>
          <strong>Lobste.rs</strong>
          <div class="muted-text">Порог score (min_score)</div>
        </div>
        <div class="special-controls">
          <input type="number" id="sp-lob-score" class="input input-num" min="1" value="${Number(lob.min_score || 15)}" aria-label="Минимум score Lobsters" />
          <label class="switch">
            <input type="checkbox" id="sp-lob-enabled" ${lob.enabled ? "checked" : ""} />
          </label>
        </div>
      </div>

      <div class="special-row">
        <div>
          <strong>GitHub Trending (общий)</strong>
          <div class="muted-text">Поиск быстрорастущих новых репо</div>
        </div>
        <label class="switch">
          <input type="checkbox" id="sp-gh-enabled" ${gh.enabled ? "checked" : ""} />
        </label>
      </div>
    `;

    // GitHub queries
    const ghQueries = gh.queries || [];
    $("#gh-queries-body").innerHTML = ghQueries.length
      ? ghQueries
          .map(
            (q) => `
          <div class="special-row" data-gh-name="${escapeHtml(q.name)}">
            <div>
              <strong>${escapeHtml(q.name)}</strong>
              <div class="muted-text"><code>${escapeHtml(q.q)}</code> · ≥ ${Number(q.min_stars || 60)}★</div>
            </div>
            <div class="special-controls">
              <label class="switch">
                <input type="checkbox" class="js-gh-toggle" ${q.enabled !== false ? "checked" : ""} />
              </label>
              <button type="button" class="btn btn-danger btn-sm js-gh-delete">Удалить</button>
            </div>
          </div>
        `
          )
          .join("")
      : `<div class="empty-state">Нет GitHub-запросов.</div>`;

    // Keywords boost
    const kws = state.sources.keywords_boost || [];
    $("#keywords-chips").innerHTML = kws
      .map(
        (kw) => `
        <span class="tag-pill">
          <span>${escapeHtml(kw)}</span>
          <button type="button" class="tag-remove js-kw-remove" data-kw="${escapeHtml(kw)}" aria-label="Удалить ${escapeHtml(kw)}">×</button>
        </span>
      `
      )
      .join("");
  }

  async function refreshStatus() {
    state.status = await api("/api/status");
    renderStatus();
  }

  async function loadInitial() {
    const [statusData, digestsData, sourcesData] = await Promise.all([
      api("/api/status"),
      api("/api/digests"),
      api("/api/sources"),
    ]);
    state.status = statusData;
    state.digests = digestsData.digests || [];
    state.sources = sourcesData;
    renderStatus();
    renderDigests();
    renderLiveFeed();
    renderSources();
  }

  function slugify(text) {
    return (
      String(text || "")
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "_")
        .replace(/^_+|_+$/g, "")
        .slice(0, 32) || `feed_${Date.now()}`
    );
  }

  function bindEvents() {
    // Theme toggle
    const savedTheme = localStorage.getItem("vibecode_radar_theme");
    if (savedTheme === "dark") {
      document.documentElement.setAttribute("data-theme", "dark");
    }
    $("#theme-toggle").addEventListener("click", () => {
      const isDark = document.documentElement.getAttribute("data-theme") === "dark";
      const next = isDark ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem("vibecode_radar_theme", next);
    });

    // Main tabs
    $$(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tab = btn.dataset.tab;
        state.activeTab = tab;
        $$(".tab-btn").forEach((b) => {
          const active = b.dataset.tab === tab;
          b.classList.toggle("is-active", active);
          b.setAttribute("aria-pressed", active ? "true" : "false");
        });
        $$(".tab-panel").forEach((panel) => {
          panel.hidden = panel.id !== `tab-${tab}`;
        });
      });
    });

    // Digests filters
    $$("[data-digest-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.digestFilter = btn.dataset.digestFilter;
        $$("[data-digest-filter]").forEach((b) => b.classList.toggle("is-active", b === btn));
        renderDigests();
      });
    });
    $("#digest-search").addEventListener("input", (e) => {
      state.digestQuery = e.target.value;
      renderDigests();
    });
    $("#digest-list").addEventListener("click", (e) => {
      const btn = e.target.closest(".digest-item");
      if (!btn) return;
      state.selectedDigest = btn.dataset.filename;
      renderDigests();
    });

    // Live feed controls
    $$("[data-live-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.liveMode = btn.dataset.liveMode;
        $$("[data-live-mode]").forEach((b) => b.classList.toggle("is-active", b === btn));
      });
    });
    $$("[data-live-cat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.liveCategory = btn.dataset.liveCat;
        $$("[data-live-cat]").forEach((b) => b.classList.toggle("is-active", b === btn));
        renderLiveFeed();
      });
    });
    $("#live-search").addEventListener("input", (e) => {
      state.liveQuery = e.target.value;
      renderLiveFeed();
    });
    $("#live-fetch-btn").addEventListener("click", async () => {
      const btn = $("#live-fetch-btn");
      btn.disabled = true;
      state.liveLoading = true;
      state.liveErrors = [];
      renderLiveFeed();
      try {
        const markSeen = $("#live-mark-seen").checked;
        const data = await api("/api/fetch", {
          method: "POST",
          body: JSON.stringify({ mode: state.liveMode, dry_run: !markSeen }),
        });
        state.liveItems = data.items || [];
        state.liveErrors = data.errors || [];
        $("#live-meta").textContent = `Собрано ${data.total_fetched}, показано ${data.new_count} (режим ${data.mode}).`;
        if (markSeen) await refreshStatus();
      } catch (err) {
        $("#live-meta").textContent = `Ошибка: ${err.message}`;
        showToast(err.message);
      } finally {
        state.liveLoading = false;
        btn.disabled = false;
        renderLiveFeed();
      }
    });

    // Sources filters
    $$("[data-src-cat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.sourceCatFilter = btn.dataset.srcCat;
        $$("[data-src-cat]").forEach((b) => b.classList.toggle("is-active", b === btn));
        renderSources();
      });
    });
    $("#sources-search").addEventListener("input", (e) => {
      state.sourceQuery = e.target.value;
      renderSources();
    });

    // Test feed button
    $("#test-feed-btn").addEventListener("click", async () => {
      const url = $("#new-feed-url").value.trim();
      const box = $("#test-feed-result");
      if (!url) {
        box.hidden = false;
        box.className = "test-result is-err";
        box.textContent = "Введите URL фида для проверки.";
        return;
      }
      $("#test-feed-btn").disabled = true;
      box.hidden = false;
      box.className = "test-result";
      box.textContent = "Проверяем фид…";
      try {
        const res = await api("/api/sources/test", {
          method: "POST",
          body: JSON.stringify({ url }),
        });
        if (res.ok) {
          box.className = "test-result is-ok";
          box.textContent = `OK: «${res.feed_title || "Без названия"}» · записей: ${res.item_count}${res.sample_title ? ` · свежая: «${res.sample_title}»` : ""}`;
          if (!$("#new-feed-name").value.trim() && res.feed_title) {
            $("#new-feed-name").value = res.feed_title;
          }
        } else {
          box.className = "test-result is-err";
          box.textContent = `Ошибка фида: ${res.error}`;
        }
      } catch (err) {
        box.className = "test-result is-err";
        box.textContent = `Ошибка: ${err.message}`;
      } finally {
        $("#test-feed-btn").disabled = false;
      }
    });

    // Add RSS feed
    $("#add-feed-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const url = $("#new-feed-url").value.trim();
      const name = $("#new-feed-name").value.trim();
      const category = $("#new-feed-category").value;
      const maxItems = Math.max(1, Math.min(100, Number($("#new-feed-max").value) || 10));

      let id = slugify(name);
      const existingIds = new Set((state.sources.rss_feeds || []).map((f) => f.id));
      while (existingIds.has(id)) {
        id = `${id.slice(0, 26)}_${Math.floor(Math.random() * 900 + 100)}`;
      }

      state.sources.rss_feeds.unshift({
        id,
        name,
        category,
        url,
        max_items: maxItems,
        enabled: true,
      });

      try {
        await saveSources(`Источник «${name}» добавлен`);
        $("#add-feed-form").reset();
        $("#new-feed-max").value = "10";
        $("#test-feed-result").hidden = true;
      } catch (err) {
        state.sources.rss_feeds.shift();
        showToast(err.message);
      }
    });

    // RSS list inline edits
    $("#rss-list").addEventListener("change", async (e) => {
      const row = e.target.closest(".rss-row");
      if (!row) return;
      const feed = state.sources.rss_feeds.find((f) => f.id === row.dataset.feedId);
      if (!feed) return;

      if (e.target.classList.contains("js-feed-toggle")) {
        feed.enabled = e.target.checked;
      } else if (e.target.classList.contains("js-feed-cat")) {
        feed.category = e.target.value;
      } else if (e.target.classList.contains("js-feed-max")) {
        feed.max_items = Math.max(1, Math.min(100, Number(e.target.value) || 10));
      } else {
        return;
      }
      try {
        await saveSources();
      } catch (err) {
        showToast(err.message);
      }
    });

    $("#rss-list").addEventListener("click", (e) => {
      const delBtn = e.target.closest(".js-feed-delete");
      if (!delBtn) return;
      const row = delBtn.closest(".rss-row");
      const feed = state.sources.rss_feeds.find((f) => f.id === row.dataset.feedId);
      if (!feed) return;
      openConfirm(
        "Удалить источник?",
        `Источник «${feed.name}» будет удалён из sources.json.`,
        async () => {
          state.sources.rss_feeds = state.sources.rss_feeds.filter((f) => f.id !== feed.id);
          await saveSources(`Источник «${feed.name}» удалён`);
        }
      );
    });

    // Special sources edits
    $("#special-sources-body").addEventListener("change", async (e) => {
      const id = e.target.id;
      if (id === "sp-ag-enabled") {
        state.sources.antigravity_changelog.enabled = e.target.checked;
      } else if (id === "sp-hn-enabled") {
        state.sources.hacker_news.enabled = e.target.checked;
      } else if (id === "sp-hn-points") {
        state.sources.hacker_news.min_points = Math.max(1, Number(e.target.value) || 120);
      } else if (id === "sp-lob-enabled") {
        state.sources.lobsters.enabled = e.target.checked;
      } else if (id === "sp-lob-score") {
        state.sources.lobsters.min_score = Math.max(1, Number(e.target.value) || 15);
      } else if (id === "sp-gh-enabled") {
        state.sources.github_trending.enabled = e.target.checked;
      } else {
        return;
      }
      try {
        await saveSources();
      } catch (err) {
        showToast(err.message);
      }
    });

    // GitHub queries edits
    $("#gh-queries-body").addEventListener("change", async (e) => {
      if (!e.target.classList.contains("js-gh-toggle")) return;
      const row = e.target.closest("[data-gh-name]");
      const item = (state.sources.github_trending.queries || []).find((q) => q.name === row.dataset.ghName);
      if (!item) return;
      item.enabled = e.target.checked;
      await saveSources();
    });

    $("#gh-queries-body").addEventListener("click", (e) => {
      const del = e.target.closest(".js-gh-delete");
      if (!del) return;
      const row = del.closest("[data-gh-name]");
      const qName = row.dataset.ghName;
      openConfirm("Удалить GitHub-запрос?", `Запрос «${qName}» будет удалён.`, async () => {
        state.sources.github_trending.queries = (state.sources.github_trending.queries || []).filter(
          (q) => q.name !== qName
        );
        await saveSources("GitHub-запрос удалён");
      });
    });

    $("#add-gh-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = slugify($("#new-gh-name").value.trim());
      const q = $("#new-gh-query").value.trim();
      const category = $("#new-gh-cat").value;
      const minStars = Math.max(1, Number($("#new-gh-stars").value) || 60);
      state.sources.github_trending.queries.push({
        name,
        category,
        q,
        min_stars: minStars,
        max_items: 10,
        enabled: true,
      });
      await saveSources("GitHub-запрос добавлен");
      $("#add-gh-form").reset();
      $("#new-gh-stars").value = "60";
    });

    // Keywords boost
    $("#keywords-chips").addEventListener("click", async (e) => {
      const btn = e.target.closest(".js-kw-remove");
      if (!btn) return;
      const kw = btn.dataset.kw;
      state.sources.keywords_boost = (state.sources.keywords_boost || []).filter((k) => k !== kw);
      await saveSources(`Ключевое слово «${kw}» удалено`);
    });

    $("#add-kw-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const kw = $("#new-kw-input").value.trim().toLowerCase();
      if (!kw) return;
      if (!state.sources.keywords_boost.includes(kw)) {
        state.sources.keywords_boost.push(kw);
        await saveSources(`Ключевое слово «${kw}» добавлено`);
      }
      $("#new-kw-input").value = "";
    });

    // Reset seen.json
    $$("[data-reset-seen]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.resetSeen;
        openConfirm(
          "Сбросить память просмотренного?",
          `Будут очищены сохранённые URL для режима «${mode}», и при следующем сборе они снова считаются новыми.`,
          async () => {
            await api("/api/seen/reset", {
              method: "POST",
              body: JSON.stringify({ mode }),
            });
            await refreshStatus();
            showToast("Память просмотренного сброшена");
          }
        );
      });
    });

    // Confirm dialog buttons
    $("#confirm-cancel").addEventListener("click", () => {
      state.confirmCallback = null;
      $("#confirm-dialog").close();
    });
    $("#confirm-ok").addEventListener("click", async () => {
      const cb = state.confirmCallback;
      state.confirmCallback = null;
      $("#confirm-dialog").close();
      if (cb) {
        try {
          await cb();
        } catch (err) {
          showToast(err.message);
        }
      }
    });

    // Send-to-chat triggers in Digests and Live Feed
    $("#digest-reader").addEventListener("click", (e) => {
      const btn = e.target.closest(".js-send-digest-item");
      if (!btn) return;
      const item = state.digestActions[Number(btn.dataset.idx)];
      if (item) openChatDialog(item);
    });
    $("#live-list").addEventListener("click", (e) => {
      const btn = e.target.closest(".js-send-live-item");
      if (!btn) return;
      const raw = state.liveVisibleItems[Number(btn.dataset.idx)];
      if (!raw) return;
      openChatDialog({
        title: raw.title,
        url: raw.url,
        section: raw.source_name,
        summary: raw.snippet,
      });
    });

    // Chat task dialog controls
    $$("[data-chat-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!state.chatItem) return;
        state.chatPreset = btn.dataset.chatPreset;
        $$("[data-chat-preset]").forEach((b) => b.classList.toggle("is-active", b === btn));
        $("#chat-prompt").value = buildTaskPrompt(state.chatItem, state.chatPreset);
      });
    });

    $("#chat-cancel-btn").addEventListener("click", () => {
      $("#chat-dialog").close();
    });

    $("#chat-copy-btn").addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText($("#chat-prompt").value);
        showToast("Промпт скопирован");
      } catch (_) {
        showToast("Не удалось скопировать промпт");
      }
    });

    $("#chat-prompt").addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
        e.preventDefault();
        $("#chat-form").requestSubmit();
      }
    });

    $("#chat-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const submitBtn = $("#chat-submit-btn");
      const statusEl = $("#chat-status");
      const title = $("#chat-title").value.trim();
      const prompt = $("#chat-prompt").value.trim();
      const model = $("#chat-model").value;
      if (!prompt) return;

      submitBtn.disabled = true;
      submitBtn.textContent = "Запускаем…";
      statusEl.hidden = true;
      try {
        const res = await api("/api/send-to-chat", {
          method: "POST",
          body: JSON.stringify({ title, prompt, model }),
        });
        $("#chat-dialog").close();
        showToast(`Чат «${res.title || title}» создан в Antigravity — открой его слева!`);
      } catch (err) {
        statusEl.hidden = false;
        statusEl.className = "test-result is-err";
        statusEl.textContent = `Не удалось создать чат: ${err.message}. Можно скопировать промпт кнопкой ниже.`;
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = "Запустить чат в Antigravity";
      }
    });
  }

  bindEvents();
  loadInitial().catch((err) => {
    showToast(`Ошибка загрузки: ${err.message}`);
  });
})();
