(() => {
  const AI_PROMPT_TEMPLATES = {
    deep_review:
      "请仔细阅读以下视频文稿与信息，为我提炼：\n" +
      "1. 核心观点与完整逻辑结构\n" +
      "2. 关键事实、方法论或实操要点\n" +
      "3. 结合我的目标给出可执行建议与潜在盲区\n\n---\n\n",
    study_notes:
      "请把以下视频内容整理成结构化 Markdown 学习笔记（适合存入 Obsidian/Notion）：\n" +
      "- 一句话核心结论\n" +
      "- 分模块知识点梳理（带小标题）\n" +
      "- 值得记住的金句/案例\n" +
      "- 课后思考题与行动清单\n\n---\n\n",
    critical:
      "请以批判性思维审视以下视频内容，帮我分析：\n" +
      "1. 作者的核心论点成立的前提条件是什么？\n" +
      "2. 哪些观点存在幸存者偏差、以偏概全或适用边界？\n" +
      "3. 对普通人来说最容易误解或踩坑的地方在哪里？\n\n---\n\n",
    quick_brief:
      "请帮我在 3 分钟内速览这个长视频：\n" +
      "1. 用 5 条要点总结全片主线\n" +
      "2. 标出最值得回看的 3 个时间戳章节及原因\n\n---\n\n",
  };

  const els = {
    envPills: document.getElementById("envPills"),
    toggleSettingsBtn: document.getElementById("toggleSettingsBtn"),
    settingsCard: document.getElementById("settingsCard"),
    customDownloadsInput: document.getElementById("customDownloadsInput"),
    saveSettingsBtn: document.getElementById("saveSettingsBtn"),
    resetSettingsBtn: document.getElementById("resetSettingsBtn"),
    settingsHint: document.getElementById("settingsHint"),
    openRootDirBtn: document.getElementById("openRootDirBtn"),
    automationBar: document.getElementById("automationBar"),
    clipboardToggle: document.getElementById("clipboardToggle"),
    clipboardBadge: document.getElementById("clipboardBadge"),
    autoDownloadOnPaste: document.getElementById("autoDownloadOnPaste"),
    autoOpenFolder: document.getElementById("autoOpenFolder"),
    urlInput: document.getElementById("urlInput"),
    modeSelect: document.getElementById("modeSelect"),
    qualityGroup: document.getElementById("qualityGroup"),
    qualitySelect: document.getElementById("qualitySelect"),
    includeSubtitles: document.getElementById("includeSubtitles"),
    downloadPlaylist: document.getElementById("downloadPlaylist"),
    parseBtn: document.getElementById("parseBtn"),
    downloadBtn: document.getElementById("downloadBtn"),
    toggleCookieBtn: document.getElementById("toggleCookieBtn"),
    cookiePanel: document.getElementById("cookiePanel"),
    openDouyinBrowserBtn: document.getElementById("openDouyinBrowserBtn"),
    openBiliBrowserBtn: document.getElementById("openBiliBrowserBtn"),
    browserCaptureBanner: document.getElementById("browserCaptureBanner"),
    browserCaptureStatus: document.getElementById("browserCaptureStatus"),
    saveBrowserCookieBtn: document.getElementById("saveBrowserCookieBtn"),
    cancelBrowserCookieBtn: document.getElementById("cancelBrowserCookieBtn"),
    cookieBrowser: document.getElementById("cookieBrowser"),
    cookieFileStatus: document.getElementById("cookieFileStatus"),
    cookieFileInput: document.getElementById("cookieFileInput"),
    cookieTextInput: document.getElementById("cookieTextInput"),
    saveCookieTextBtn: document.getElementById("saveCookieTextBtn"),
    clearCookieBtn: document.getElementById("clearCookieBtn"),
    formAlert: document.getElementById("formAlert"),
    previewCard: document.getElementById("previewCard"),
    previewBody: document.getElementById("previewBody"),
    closePreviewBtn: document.getElementById("closePreviewBtn"),
    tasksCount: document.getElementById("tasksCount"),
    taskList: document.getElementById("taskList"),
    includePromptToggle: document.getElementById("includePromptToggle"),
    promptTemplateSelect: document.getElementById("promptTemplateSelect"),
    customPromptBox: document.getElementById("customPromptBox"),
    customPromptInput: document.getElementById("customPromptInput"),
    mdModal: document.getElementById("mdModal"),
    mdModalTitle: document.getElementById("mdModalTitle"),
    mdModalContent: document.getElementById("mdModalContent"),
    closeModalBtn: document.getElementById("closeModalBtn"),
    modalCopyRawBtn: document.getElementById("modalCopyRawBtn"),
    modalCopyWithPromptBtn: document.getElementById("modalCopyWithPromptBtn"),
    toast: document.getElementById("toast"),
  };

  let currentModalMarkdown = "";
  let pollTimer = null;
  let browserPollTimer = null;

  function showToast(msg) {
    els.toast.textContent = msg;
    els.toast.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => els.toast.classList.add("hidden"), 2600);
  }

  function showAlert(msg) {
    if (!msg) {
      els.formAlert.classList.add("hidden");
      els.formAlert.textContent = "";
      return;
    }
    els.formAlert.textContent = msg;
    els.formAlert.classList.remove("hidden");
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatBytes(bytes) {
    if (!bytes) return "";
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function getCookieConfig() {
    const selected = document.querySelector('input[name="cookieMode"]:checked');
    return {
      cookie_mode: selected ? selected.value : "none",
      cookie_browser: els.cookieBrowser.value,
    };
  }

  function syncCookieInputs() {
    const mode = getCookieConfig().cookie_mode;
    els.cookieBrowser.disabled = mode !== "browser";
  }

  function syncModeControls() {
    const isVideo = els.modeSelect.value === "video";
    els.qualitySelect.disabled = !isVideo;
    els.qualityGroup.classList.toggle("disabled", !isVideo);
    if (els.modeSelect.value === "subtitle_only") {
      els.includeSubtitles.checked = true;
    }
  }

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, options);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `请求失败 (${resp.status})`);
    }
    return data;
  }

  function renderCookieStatus(cookieInfo) {
    if (cookieInfo && cookieInfo.has_cookies_file) {
      els.cookieFileStatus.textContent = `已加载本地 cookies.txt（${cookieInfo.cookie_entries} 条，更新于 ${cookieInfo.updated_at}）`;
      els.cookieFileStatus.style.color = "#047857";
    } else {
      els.cookieFileStatus.textContent = "尚未保存本地 cookies.txt";
      els.cookieFileStatus.style.color = "";
    }
  }

  async function loadStatus() {
    try {
      const data = await apiFetch("/api/status");
      const ffPill = data.ffmpeg_available
        ? `<span class="pill pill-ok">FFmpeg 已就绪</span>`
        : `<span class="pill pill-warn">未检测到 FFmpeg</span>`;
      const ytdlpPill = `<span class="pill pill-ok">yt-dlp ${escapeHtml(data.yt_dlp_version)}</span>`;
      const cookiePill = data.cookies?.has_cookies_file
        ? `<span class="pill pill-ok">已配置 cookies.txt</span>`
        : `<span class="pill pill-muted">未配置 cookies.txt</span>`;

      els.envPills.innerHTML = `${ytdlpPill}${ffPill}${cookiePill}`;
      renderCookieStatus(data.cookies);

      if (data.cookies?.has_cookies_file) {
        const fileRadio = document.querySelector('input[name="cookieMode"][value="file"]');
        if (fileRadio && getCookieConfig().cookie_mode === "none") {
          fileRadio.checked = true;
          syncCookieInputs();
        }
      }
    } catch (err) {
      els.envPills.innerHTML = `<span class="pill pill-warn">状态检测失败</span>`;
    }
  }

  function platformBadge(platform) {
    if (platform === "bilibili") return `<span class="badge badge-bili">B站</span>`;
    if (platform === "douyin") return `<span class="badge badge-douyin">抖音</span>`;
    return `<span class="badge">其他</span>`;
  }

  function modeLabel(mode) {
    if (mode === "audio") return "音频 MP3";
    if (mode === "subtitle_only") return "仅字幕文稿";
    return "视频 MP4";
  }

  function renderPreview(info) {
    const subs = (info.available_subtitles || []).length
      ? `可用字幕: ${info.available_subtitles.join(", ")}`
      : "未发现公开字幕（部分平台需登录 Cookie 才能读取 AI 字幕）";

    const thumbHtml = info.thumbnail
      ? `<img class="preview-thumb" src="${escapeHtml(info.thumbnail)}" alt="封面" referrerpolicy="no-referrer" />`
      : "";

    const playlistNote = info.is_playlist
      ? `<span class="badge badge-warn">合集 / 多P（约 ${info.entry_count} 项）</span>`
      : "";

    const multiUrlNote =
      (info.extracted_urls || []).length > 1
        ? `<p class="task-submeta">共识别到 ${info.extracted_urls.length} 个链接（上方仅预览第 1 个，点击开始下载将全部加入队列）。</p>`
        : "";

    els.previewBody.innerHTML = `
      <div class="preview-layout">
        ${thumbHtml}
        <div class="preview-info">
          <h3 class="preview-title">${escapeHtml(info.title)}</h3>
          <div class="meta-badges">
            ${platformBadge(info.platform)}
            <span class="badge">作者: ${escapeHtml(info.uploader)}</span>
            <span class="badge">时长: ${escapeHtml(info.duration_str)}</span>
            ${playlistNote}
          </div>
          <div class="task-submeta">${escapeHtml(subs)}</div>
          <p class="preview-desc">${escapeHtml(info.description || "暂无简介")}</p>
          ${multiUrlNote}
          <button type="button" class="btn btn-primary btn-small" id="confirmPreviewDownloadBtn">确认并开始下载</button>
        </div>
      </div>
    `;
    els.previewCard.classList.remove("hidden");

    document.getElementById("confirmPreviewDownloadBtn").addEventListener("click", () => {
      submitTasks();
    });
  }

  async function handleParse() {
    showAlert("");
    const text = els.urlInput.value.trim();
    if (!text) {
      showAlert("请先粘贴 B 站或抖音的视频链接或分享口令");
      return;
    }

    els.parseBtn.disabled = true;
    els.parseBtn.textContent = "解析中...";
    try {
      const cfg = getCookieConfig();
      const info = await apiFetch("/api/parse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, ...cfg }),
      });
      renderPreview(info);
    } catch (err) {
      showAlert(err.message);
    } finally {
      els.parseBtn.disabled = false;
      els.parseBtn.textContent = "先解析预览";
    }
  }

  async function submitTasks(clearInputOnSuccess = false) {
    showAlert("");
    const text = els.urlInput.value.trim();
    if (!text) {
      showAlert("请先粘贴至少一个有效视频链接");
      return;
    }

    els.downloadBtn.disabled = true;
    els.downloadBtn.textContent = "创建任务中...";
    try {
      const cfg = getCookieConfig();
      const res = await apiFetch("/api/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          mode: els.modeSelect.value,
          quality: els.qualitySelect.value,
          include_subtitles: els.includeSubtitles.checked,
          download_playlist: els.downloadPlaylist.checked,
          auto_open_folder: els.autoOpenFolder.checked,
          ...cfg,
        }),
      });
      showToast(`已创建 ${res.count} 个下载任务`);
      els.previewCard.classList.add("hidden");
      if (clearInputOnSuccess) {
        els.urlInput.value = "";
      }
      await loadTasks();
    } catch (err) {
      showAlert(err.message);
    } finally {
      els.downloadBtn.disabled = false;
      els.downloadBtn.textContent = "立即开始下载";
    }
  }

  async function copyTextReliable(text) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      await apiFetch("/api/clipboard/copy", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
    }
  }

  function getActivePromptPrefix() {
    const key = els.promptTemplateSelect.value;
    if (key === "custom") {
      const custom = els.customPromptInput.value.trim();
      return custom ? custom + "\n\n---\n\n" : AI_PROMPT_TEMPLATES.deep_review;
    }
    return AI_PROMPT_TEMPLATES[key] || AI_PROMPT_TEMPLATES.deep_review;
  }

  async function copyMarkdownForTask(taskId, withPromptOverride = null) {
    try {
      const data = await apiFetch(`/api/tasks/${taskId}/markdown`);
      const usePrompt =
        withPromptOverride !== null ? withPromptOverride : els.includePromptToggle.checked;
      const payload = usePrompt ? getActivePromptPrefix() + data.markdown : data.markdown;
      await copyTextReliable(payload);
      showToast(usePrompt ? "已附带 AI 提示词复制到剪贴板" : "已复制视频 Markdown 文稿");
    } catch (err) {
      showToast("复制失败：" + err.message);
    }
  }

  async function openMarkdownModal(taskId) {
    try {
      const data = await apiFetch(`/api/tasks/${taskId}/markdown`);
      currentModalMarkdown = data.markdown;
      els.mdModalTitle.textContent = data.title || "AI 文稿预览";
      els.mdModalContent.textContent = data.markdown;
      els.mdModal.classList.remove("hidden");
    } catch (err) {
      showToast(err.message);
    }
  }

  function renderTasks(tasks) {
    els.tasksCount.textContent = `共 ${tasks.length} 条记录`;
    if (!tasks.length) {
      els.taskList.innerHTML = `<div class="empty-state">暂无任务。请在上方粘贴 B 站或抖音链接开始提取。</div>`;
      return;
    }

    els.taskList.innerHTML = tasks
      .map((t) => {
        const isRunning = ["queued", "downloading", "postprocessing"].includes(t.status);
        const isDone = t.status === "completed";
        const isFailed = t.status === "failed";

        let statusBadge = `<span class="badge">${escapeHtml(t.status_text)}</span>`;
        if (isDone && t.has_subtitle) {
          statusBadge = `<span class="badge badge-ok">已提取字幕</span>`;
        } else if (isDone && t.has_chapters) {
          statusBadge = `<span class="badge badge-ok">已提取官方摘要与章节</span>`;
        } else if (isDone && !t.has_subtitle) {
          statusBadge = `<span class="badge badge-warn">无自带字幕（已生成信息卡）</span>`;
        } else if (isFailed) {
          statusBadge = `<span class="badge badge-err">失败</span>`;
        }

        const progressHtml = isRunning
          ? `
            <div class="progress-wrap">
              <div class="progress-track">
                <div class="progress-fill" style="width: ${Number(t.progress || 0)}%"></div>
              </div>
              <div class="progress-info">
                <span>${escapeHtml(t.status_text)}</span>
                <span>${escapeHtml(t.speed || "")} ${t.eta ? "ETA " + escapeHtml(t.eta) : ""}</span>
              </div>
            </div>
          `
          : "";

        const errorHtml = t.error ? `<div class="task-error">${escapeHtml(t.error)}</div>` : "";
        const snippetHtml =
          isDone && t.transcript_preview
            ? `<div class="task-preview-snippet">${escapeHtml(t.transcript_preview)}${
                t.transcript_preview.length >= 500 ? "..." : ""
              }</div>`
            : "";

        const fileChips = (t.files || [])
          .map(
            (f) =>
              `<a class="file-chip" href="/api/files/${encodeURIComponent(t.id)}/${encodeURIComponent(
                f.name
              )}" download>${escapeHtml(f.name)} (${formatBytes(f.size)})</a>`
          )
          .join("");

        const actionsHtml = isRunning
          ? `<button type="button" class="btn btn-small btn-danger-outline" data-action="cancel" data-id="${escapeHtml(
              t.id
            )}">取消任务</button>`
          : `
            ${
              isDone && t.ai_markdown_file
                ? `<button type="button" class="btn btn-small btn-primary" data-action="copy-ai" data-id="${escapeHtml(
                    t.id
                  )}">一键复制给 AI</button>
                   <button type="button" class="btn btn-small btn-secondary" data-action="view-md" data-id="${escapeHtml(
                     t.id
                   )}">查看文稿</button>`
                : ""
            }
            <button type="button" class="btn btn-small btn-ghost" data-action="open-folder" data-id="${escapeHtml(
              t.id
            )}">打开本地目录</button>
            <button type="button" class="btn btn-small btn-danger-outline" data-action="delete" data-id="${escapeHtml(
              t.id
            )}">删除</button>
            ${fileChips}
          `;

        return `
          <article class="task-item">
            <div class="task-top">
              <div>
                <h3 class="task-title">${escapeHtml(t.title)}</h3>
                <div class="meta-badges">
                  ${platformBadge(t.platform)}
                  <span class="badge">${modeLabel(t.mode)}</span>
                  ${t.uploader ? `<span class="badge">作者: ${escapeHtml(t.uploader)}</span>` : ""}
                  ${t.duration_str && t.duration_str !== "未知" ? `<span class="badge">${escapeHtml(t.duration_str)}</span>` : ""}
                  ${statusBadge}
                </div>
                ${isDone && t.folder_display ? `<div class="task-folder-path">目录：${escapeHtml(t.folder_display)}</div>` : ""}
              </div>
              <div class="task-submeta">${escapeHtml(t.created_at || "")}</div>
            </div>
            ${progressHtml}
            ${errorHtml}
            ${snippetHtml}
            <div class="task-actions">${actionsHtml}</div>
          </article>
        `;
      })
      .join("");
  }

  async function loadTasks() {
    try {
      const data = await apiFetch("/api/tasks");
      const tasks = data.tasks || [];
      renderTasks(tasks);
      const hasActive = tasks.some((t) => ["queued", "downloading", "postprocessing"].includes(t.status));
      clearTimeout(pollTimer);
      pollTimer = setTimeout(loadTasks, hasActive ? 1200 : 5000);
    } catch {
      clearTimeout(pollTimer);
      pollTimer = setTimeout(loadTasks, 5000);
    }
  }

  els.taskList.addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-action]");
    if (!btn) return;
    const action = btn.dataset.action;
    const taskId = btn.dataset.id;

    try {
      if (action === "copy-ai") {
        await copyMarkdownForTask(taskId);
      } else if (action === "view-md") {
        await openMarkdownModal(taskId);
      } else if (action === "open-folder") {
        const res = await apiFetch(`/api/tasks/${taskId}/open-folder`, { method: "POST" });
        showToast("已打开目录：" + (res.path || ""));
      } else if (action === "cancel") {
        await apiFetch(`/api/tasks/${taskId}/cancel`, { method: "POST" });
        showToast("已请求取消任务");
        loadTasks();
      } else if (action === "delete") {
        const alsoFiles = window.confirm("是否同时删除本地已下载的视频/字幕文件？\n点击“确定”连同文件一起删除，点击“取消”仅删除界面记录。");
        await apiFetch(`/api/tasks/${taskId}?delete_files=${alsoFiles}`, { method: "DELETE" });
        showToast("已删除记录");
        loadTasks();
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  els.modeSelect.addEventListener("change", syncModeControls);
  document.querySelectorAll('input[name="cookieMode"]').forEach((el) => {
    el.addEventListener("change", syncCookieInputs);
  });

  els.toggleCookieBtn.addEventListener("click", () => {
    els.cookiePanel.classList.toggle("hidden");
  });

  els.cookieFileInput.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const formData = new FormData();
    formData.append("file", file);
    try {
      const status = await apiFetch("/api/cookies", { method: "POST", body: formData });
      renderCookieStatus(status);
      document.querySelector('input[name="cookieMode"][value="file"]').checked = true;
      syncCookieInputs();
      loadStatus();
      showToast("已保存 cookies.txt");
    } catch (err) {
      showToast(err.message);
    } finally {
      e.target.value = "";
    }
  });

  els.saveCookieTextBtn.addEventListener("click", async () => {
    const content = els.cookieTextInput.value.trim();
    if (!content) {
      showToast("请先粘贴 Cookie 内容");
      return;
    }
    try {
      const status = await apiFetch("/api/cookies", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content }),
      });
      renderCookieStatus(status);
      document.querySelector('input[name="cookieMode"][value="file"]').checked = true;
      syncCookieInputs();
      els.cookieTextInput.value = "";
      loadStatus();
      showToast("已保存 Cookie 文本");
    } catch (err) {
      showToast(err.message);
    }
  });

  els.clearCookieBtn.addEventListener("click", async () => {
    try {
      const status = await apiFetch("/api/cookies", { method: "DELETE" });
      renderCookieStatus(status);
      loadStatus();
      showToast("已清除本地 cookies.txt");
    } catch (err) {
      showToast(err.message);
    }
  });

  function renderClipboardStatus(st) {
    if (!st) return;
    els.clipboardToggle.checked = Boolean(st.enabled);
    els.automationBar.classList.toggle("active", Boolean(st.enabled));
    if (st.enabled) {
      els.clipboardBadge.className = "badge badge-ok";
      els.clipboardBadge.textContent = st.captured_count
        ? `监听中 · 已捕获 ${st.captured_count} 条`
        : "监听中";
    } else {
      els.clipboardBadge.className = "badge";
      els.clipboardBadge.textContent = "未开启";
    }
  }

  async function loadClipboardStatus() {
    try {
      const st = await apiFetch("/api/clipboard/status");
      renderClipboardStatus(st);
    } catch {
      // ignore
    }
  }

  els.openRootDirBtn.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/downloads/open-root", { method: "POST" });
      showToast("已打开目录：" + (res.path || ""));
    } catch (err) {
      showToast(err.message);
    }
  });

  els.clipboardToggle.addEventListener("change", async () => {
    try {
      const cfg = getCookieConfig();
      const st = await apiFetch("/api/clipboard/toggle", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled: els.clipboardToggle.checked,
          mode: els.modeSelect.value,
          quality: els.qualitySelect.value,
          include_subtitles: els.includeSubtitles.checked,
          download_playlist: els.downloadPlaylist.checked,
          auto_open_folder: els.autoOpenFolder.checked,
          cookie_mode: cfg.cookie_mode === "none" ? "auto" : cfg.cookie_mode,
          cookie_browser: cfg.cookie_browser,
        }),
      });
      renderClipboardStatus(st);
      showToast(st.enabled ? "已开启剪贴板监听：在抖音/B站复制链接后将自动分类下载" : "已关闭剪贴板监听");
    } catch (err) {
      showToast(err.message);
    }
  });

  els.urlInput.addEventListener("paste", () => {
    if (!els.autoDownloadOnPaste.checked) return;
    setTimeout(() => {
      const text = els.urlInput.value.trim();
      if (/https?:\/\//i.test(text)) {
        submitTasks(true);
      }
    }, 120);
  });

  els.parseBtn.addEventListener("click", handleParse);
  els.downloadBtn.addEventListener("click", () => submitTasks(false));
  els.closePreviewBtn.addEventListener("click", () => els.previewCard.classList.add("hidden"));
  els.closeModalBtn.addEventListener("click", () => els.mdModal.classList.add("hidden"));
  els.mdModal.addEventListener("click", (e) => {
    if (e.target === els.mdModal) els.mdModal.classList.add("hidden");
  });

  els.modalCopyRawBtn.addEventListener("click", async () => {
    try {
      await copyTextReliable(currentModalMarkdown);
      showToast("已复制 Markdown 正文");
    } catch (err) {
      showToast("复制失败：" + err.message);
    }
  });

  els.modalCopyWithPromptBtn.addEventListener("click", async () => {
    try {
      await copyTextReliable(getActivePromptPrefix() + currentModalMarkdown);
      showToast("已附带 AI 提示词复制");
    } catch (err) {
      showToast("复制失败：" + err.message);
    }
  });

  async function startBrowserCookie(site) {
    try {
      const state = await apiFetch("/api/cookies/browser/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ site }),
      });
      updateBrowserCaptureUI(state);
      pollBrowserCookieStatus();
    } catch (err) {
      showToast(err.message);
    }
  }

  function updateBrowserCaptureUI(browserState) {
    if (!browserState) return;
    if (browserState.active) {
      els.browserCaptureBanner.classList.remove("hidden");
      els.browserCaptureStatus.textContent = browserState.status_text || "请在弹出的浏览器窗口中完成操作...";
      els.openDouyinBrowserBtn.disabled = true;
      els.openBiliBrowserBtn.disabled = true;
    } else {
      els.browserCaptureBanner.classList.add("hidden");
      els.openDouyinBrowserBtn.disabled = false;
      els.openBiliBrowserBtn.disabled = false;
    }
  }

  async function pollBrowserCookieStatus() {
    clearTimeout(browserPollTimer);
    try {
      const data = await apiFetch("/api/cookies/browser/status");
      updateBrowserCaptureUI(data.browser);
      if (data.browser?.active) {
        browserPollTimer = setTimeout(pollBrowserCookieStatus, 1200);
      } else {
        if (data.cookies?.has_cookies_file) {
          const fileRadio = document.querySelector('input[name="cookieMode"][value="file"]');
          if (fileRadio) {
            fileRadio.checked = true;
            syncCookieInputs();
          }
          loadStatus();
        }
        if (data.browser?.last_saved_count > 0) {
          showToast(`已成功保存 Cookie（共 ${data.browser.last_saved_count} 条）`);
        } else if (data.browser?.error) {
          showToast(data.browser.error);
        }
      }
    } catch {
      // ignore transient poll errors
    }
  }

  els.openDouyinBrowserBtn.addEventListener("click", () => startBrowserCookie("douyin"));
  els.openBiliBrowserBtn.addEventListener("click", () => startBrowserCookie("bilibili"));

  els.saveBrowserCookieBtn.addEventListener("click", async () => {
    els.saveBrowserCookieBtn.disabled = true;
    try {
      const res = await apiFetch("/api/cookies/browser/save", { method: "POST" });
      updateBrowserCaptureUI(res);
      renderCookieStatus(res.cookies);
      if (res.cookies?.has_cookies_file) {
        const fileRadio = document.querySelector('input[name="cookieMode"][value="file"]');
        if (fileRadio) {
          fileRadio.checked = true;
          syncCookieInputs();
        }
        loadStatus();
      }
      showToast(res.status_text || "已保存 Cookie");
    } catch (err) {
      showToast(err.message);
    } finally {
      els.saveBrowserCookieBtn.disabled = false;
    }
  });

  els.cancelBrowserCookieBtn.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/cookies/browser/cancel", { method: "POST" });
      updateBrowserCaptureUI(res);
      showToast("已取消 Cookie 获取");
    } catch (err) {
      showToast(err.message);
    }
  });

  const savedPromptPref = localStorage.getItem("includePromptToggle");
  if (savedPromptPref !== null) {
    els.includePromptToggle.checked = savedPromptPref === "true";
  }
  els.includePromptToggle.addEventListener("change", () => {
    localStorage.setItem("includePromptToggle", String(els.includePromptToggle.checked));
  });

  const savedTemplate = localStorage.getItem("promptTemplateSelect");
  if (savedTemplate && (savedTemplate === "custom" || AI_PROMPT_TEMPLATES[savedTemplate])) {
    els.promptTemplateSelect.value = savedTemplate;
  }
  const savedCustomPrompt = localStorage.getItem("customPromptInput");
  if (savedCustomPrompt !== null) {
    els.customPromptInput.value = savedCustomPrompt;
  }
  function syncPromptTemplateUI() {
    els.customPromptBox.classList.toggle("hidden", els.promptTemplateSelect.value !== "custom");
  }
  els.promptTemplateSelect.addEventListener("change", () => {
    localStorage.setItem("promptTemplateSelect", els.promptTemplateSelect.value);
    syncPromptTemplateUI();
  });
  els.customPromptInput.addEventListener("input", () => {
    localStorage.setItem("customPromptInput", els.customPromptInput.value);
  });
  syncPromptTemplateUI();

  async function loadSettings() {
    try {
      const st = await apiFetch("/api/settings");
      els.customDownloadsInput.value = st.custom_downloads_dir || "";
      els.settingsHint.textContent = `当前保存位置：${st.downloads_dir}`;
    } catch {
      // ignore
    }
  }

  els.toggleSettingsBtn.addEventListener("click", () => {
    els.settingsCard.classList.toggle("hidden");
    if (!els.settingsCard.classList.contains("hidden")) {
      loadSettings();
    }
  });

  els.saveSettingsBtn.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ downloads_dir: els.customDownloadsInput.value.trim() }),
      });
      els.settingsHint.textContent = `当前保存位置：${res.downloads_dir}`;
      showToast("已更新下载保存目录");
      loadStatus();
    } catch (err) {
      showToast(err.message);
    }
  });

  els.resetSettingsBtn.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ downloads_dir: "" }),
      });
      els.customDownloadsInput.value = "";
      els.settingsHint.textContent = `当前保存位置：${res.downloads_dir}`;
      showToast("已恢复默认保存目录");
      loadStatus();
    } catch (err) {
      showToast(err.message);
    }
  });

  const params = new URLSearchParams(window.location.search);
  const prefill = params.get("prefill");
  if (prefill && !els.urlInput.value.trim()) {
    els.urlInput.value = prefill;
  }

  syncModeControls();
  syncCookieInputs();
  loadClipboardStatus();
  loadStatus().then(() => {
    const cookieMode = getCookieConfig().cookie_mode;
    const isDouyinPrefill = prefill && /douyin\.com/i.test(prefill);
    if (prefill && !isDouyinPrefill && cookieMode !== "file") {
      els.cookiePanel.classList.remove("hidden");
    }
  });
  loadTasks();
})();
