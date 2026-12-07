/* ============================================================
   KAGGLE CLOUD DRIVE - VS CODE STYLE CODE & TEXT EDITOR
   ============================================================ */

const Editor = {
  currentFilePath: null,
  currentFileEncoding: "utf-8",
  currentFileNewline: "\n",
  isDirty: false,
  isSaving: false,
  openRequestSequence: 0,
  aceInstance: null,
  fontSize: 14,
  isWrapped: true,

  init() {
    const textarea = document.getElementById("editorTextarea");
    if (!textarea) return;

    if (window.ace) {
      try {
        const aceContainer = document.getElementById("aceEditorContainer");
        if (aceContainer) {
          aceContainer.style.display = "block";
          textarea.style.display = "none";

          this.aceInstance = ace.edit("aceEditorContainer");
          // VS Code style dark theme
          this.aceInstance.setTheme("ace/theme/tomorrow_night_eighties");
          this.aceInstance.setFontSize(this.fontSize + "px");
          this.aceInstance.setShowPrintMargin(false);
          this.aceInstance.session.setTabSize(4);
          this.aceInstance.session.setUseSoftTabs(true);
          this.aceInstance.session.setUseWrapMode(this.isWrapped);
          this.aceInstance.setHighlightActiveLine(true);
          this.aceInstance.setDisplayIndentGuides(true);
          this.aceInstance.setOptions({
            scrollPastEnd: 0.1,
            vScrollBarAlwaysVisible: false,
            autoScrollEditorIntoView: false,
            animatedScroll: true,
          });

          // Track edits
          this.aceInstance.on("change", () => {
            if (this.currentFilePath) {
              this.setDirty(true);
              this.updateStatusInfo();
            }
          });

          // Track cursor position (Ln X, Col Y)
          this.aceInstance.selection.on("changeCursor", () => {
            this.updateStatusInfo();
          });

          // Add Ctrl+S / Cmd+S shortcut
          this.aceInstance.commands.addCommand({
            name: "saveFile",
            bindKey: { win: "Ctrl-S", mac: "Command-S" },
            exec: () => {
              this.saveCurrentFile();
            }
          });
        }
      } catch (_) {
        this.aceInstance = null;
      }
    }

    // Fallback for standard textarea
    if (!this.aceInstance) {
      textarea.style.display = "block";
      textarea.addEventListener("keydown", (e) => {
        if (e.key === "Tab") {
          e.preventDefault();
          const start = textarea.selectionStart;
          const end = textarea.selectionEnd;
          textarea.value = textarea.value.substring(0, start) + "    " + textarea.value.substring(end);
          textarea.selectionStart = textarea.selectionEnd = start + 4;
          this.setDirty(true);
        } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
          e.preventDefault();
          this.saveCurrentFile();
        }
      });

      textarea.addEventListener("input", () => {
        if (this.currentFilePath) {
          this.setDirty(true);
        }
        this.updateStatusInfo();
      });

      textarea.addEventListener("click", () => {
        this.updateStatusInfo();
      });
      textarea.addEventListener("keyup", () => {
        this.updateStatusInfo();
      });
    }

    window.addEventListener("resize", () => {
      if (this.aceInstance) {
        this.aceInstance.resize();
        this.aceInstance.renderer.updateFull();
      }
    });
  },

  getAceMode(ext) {
    const modes = {
      py: "ace/mode/python",
      pyw: "ace/mode/python",
      pyi: "ace/mode/python",
      ipynb: "ace/mode/json",
      js: "ace/mode/javascript",
      mjs: "ace/mode/javascript",
      cjs: "ace/mode/javascript",
      jsx: "ace/mode/jsx",
      ts: "ace/mode/typescript",
      mts: "ace/mode/typescript",
      cts: "ace/mode/typescript",
      tsx: "ace/mode/tsx",
      json: "ace/mode/json",
      jsonc: "ace/mode/json",
      jsonl: "ace/mode/json",
      ndjson: "ace/mode/json",
      yaml: "ace/mode/yaml",
      yml: "ace/mode/yaml",
      toml: "ace/mode/toml",
      ini: "ace/mode/ini",
      conf: "ace/mode/ini",
      cfg: "ace/mode/ini",
      env: "ace/mode/sh",
      properties: "ace/mode/properties",
      html: "ace/mode/html",
      htm: "ace/mode/html",
      xml: "ace/mode/xml",
      css: "ace/mode/css",
      scss: "ace/mode/scss",
      sass: "ace/mode/sass",
      less: "ace/mode/less",
      md: "ace/mode/markdown",
      markdown: "ace/mode/markdown",
      sh: "ace/mode/sh",
      bash: "ace/mode/sh",
      zsh: "ace/mode/sh",
      fish: "ace/mode/sh",
      ps1: "ace/mode/powershell",
      bat: "ace/mode/batchfile",
      cmd: "ace/mode/batchfile",
      sql: "ace/mode/sql",
      c: "ace/mode/c_cpp",
      cpp: "ace/mode/c_cpp",
      cc: "ace/mode/c_cpp",
      h: "ace/mode/c_cpp",
      hpp: "ace/mode/c_cpp",
      java: "ace/mode/java",
      kt: "ace/mode/kotlin",
      cs: "ace/mode/csharp",
      php: "ace/mode/php",
      rb: "ace/mode/ruby",
      pl: "ace/mode/perl",
      lua: "ace/mode/lua",
      swift: "ace/mode/swift",
      dart: "ace/mode/dart",
      rs: "ace/mode/rust",
      go: "ace/mode/golang",
      dockerfile: "ace/mode/dockerfile",
      makefile: "ace/mode/makefile",
      diff: "ace/mode/diff",
      patch: "ace/mode/diff"
    };
    return modes[ext.toLowerCase()] || "ace/mode/text";
  },

  updateTabIcon(ext) {
    const tabIcon = document.getElementById("editorTabIcon");
    if (!tabIcon) return;
    const icons = {
      py: "fa-brands fa-python text-blue-400",
      ipynb: "fa-solid fa-book-bookmark text-amber-500",
      js: "fa-brands fa-js text-yellow-400",
      json: "fa-solid fa-brackets-curly text-emerald-400",
      html: "fa-brands fa-html5 text-orange-500",
      css: "fa-brands fa-css3-alt text-sky-400",
      md: "fa-brands fa-markdown text-blue-400",
      sh: "fa-solid fa-terminal text-emerald-400",
      log: "fa-solid fa-file-lines text-slate-300",
      pid: "fa-solid fa-file-lines text-amber-400"
    };
    tabIcon.className = icons[ext.toLowerCase()] || "fa-solid fa-file-code text-brand-400";
  },

  stripAnsiColors(content) {
    return String(content || "").replace(/\x1b\[[0-?]*[ -/]*m/g, "");
  },

  async openFile(path) {
    if (window.App && typeof App.hideContextMenu === "function") {
      App.hideContextMenu();
    }
    if (this.isSaving) {
      UI.toast(t("editor_saving"), "warning");
      return;
    }
    if (this.isDirty) {
      this.promptUnsavedChanges();
      return;
    }
    const requestSequence = ++this.openRequestSequence;
    try {
      UI.toast(t("editor_loading_toast"), "info", 1500);
      const data = await API.getFileContent(path);
      if (requestSequence !== this.openRequestSequence) return;
      if (this.isDirty) {
        this.openRequestSequence += 1;
        this.promptUnsavedChanges();
        return;
      }
      const editorContent = this.stripAnsiColors(data.content || "");

      this.currentFilePath = data.path;
      this.currentFileEncoding = data.encoding || "utf-8";
      this.currentFileNewline = data.newline || "\n";
      this.updateFileFormatInfo();

      const titleEl = document.getElementById("editorFileName");
      if (titleEl) titleEl.textContent = data.name;

      const ext = (data.name.split(".").pop() || "").toLowerCase();
      this.updateTabIcon(ext);
      this.updateRunButton(data.name);

      const langModeEl = document.getElementById("editorLanguageMode");
      if (langModeEl) {
        langModeEl.textContent = ext ? ext.toUpperCase() : "TEXT";
      }

      if (this.aceInstance) {
        this.aceInstance.session.setMode(this.getAceMode(ext));
        this.aceInstance.session.setNewLineMode(
          this.currentFileNewline === "\r\n" ? "windows" : "unix"
        );
        this.aceInstance.setValue(editorContent, -1);
        this.aceInstance.clearSelection();
      } else {
        const textarea = document.getElementById("editorTextarea");
        if (textarea) textarea.value = editorContent;
      }

      this.isDirty = false;
      this.setDirty(false);
      this.updateStatusInfo();
      UI.openModal("editorModal");

      if (this.aceInstance) {
        setTimeout(() => {
          this.aceInstance.resize();
          this.aceInstance.renderer.updateFull();
          this.aceInstance.focus();
        }, 100);
      }
    } catch (err) {
      if (requestSequence !== this.openRequestSequence) return;
      UI.toast(err.message, "error");
    }
  },

  getContent() {
    if (this.aceInstance) {
      return this.aceInstance.getValue();
    }
    const textarea = document.getElementById("editorTextarea");
    return textarea ? textarea.value : "";
  },

  setDirty(dirty) {
    this.isDirty = dirty;
    const dirtyIndicator = document.getElementById("editorDirtyIndicator");
    if (dirtyIndicator) {
      dirtyIndicator.style.display = dirty ? "inline-block" : "none";
    }
  },

  updateFileFormatInfo() {
    const encodingEl = document.getElementById("editorEncodingInfo");
    const newlineEl = document.getElementById("editorNewlineInfo");
    if (encodingEl) encodingEl.textContent = this.currentFileEncoding.toUpperCase();
    if (newlineEl) {
      newlineEl.textContent = this.currentFileNewline === "\r\n"
        ? "CRLF"
        : this.currentFileNewline === "\r" ? "CR" : "LF";
    }
  },

  changeFontSize(delta) {
    this.fontSize = Math.min(24, Math.max(11, this.fontSize + delta));
    const fontText = document.getElementById("editorFontSizeText");
    if (fontText) fontText.textContent = this.fontSize + "px";

    if (this.aceInstance) {
      this.aceInstance.setFontSize(this.fontSize + "px");
    } else {
      const textarea = document.getElementById("editorTextarea");
      if (textarea) textarea.style.fontSize = this.fontSize + "px";
    }
  },

  toggleWordWrap() {
    this.isWrapped = !this.isWrapped;
    const wrapBtn = document.getElementById("editorWrapBtn");
    if (wrapBtn) {
      wrapBtn.classList.toggle("bg-brand-600", this.isWrapped);
      wrapBtn.classList.toggle("text-white", this.isWrapped);
    }

    if (this.aceInstance) {
      this.aceInstance.session.setUseWrapMode(this.isWrapped);
    } else {
      const textarea = document.getElementById("editorTextarea");
      if (textarea) textarea.style.whiteSpace = this.isWrapped ? "pre-wrap" : "pre";
    }
    UI.toast(this.isWrapped ? t("editor_wrap_on") : t("editor_wrap_off"), "info", 1200);
  },

  toggleFullscreen() {
    const modalContent = document.querySelector("#editorModal .modal-content");
    if (modalContent) {
      const isFull = modalContent.classList.contains("h-screen");
      if (isFull) {
        modalContent.classList.remove("h-screen", "max-w-full", "rounded-none");
        modalContent.classList.add("h-[90vh]", "max-w-6xl", "rounded-2xl");
      } else {
        modalContent.classList.remove("h-[90vh]", "max-w-6xl", "rounded-2xl");
        modalContent.classList.add("h-screen", "max-w-full", "rounded-none");
      }
      if (this.aceInstance) {
        setTimeout(() => {
          this.aceInstance.resize();
          this.aceInstance.renderer.updateFull();
        }, 80);
      }
    }
  },

  updateStatusInfo() {
    const infoEl = document.getElementById("editorStatusInfo");
    const cursorEl = document.getElementById("editorCursorPosition");

    const content = this.getContent();
    const lines = content.split("\n").length;
    const chars = content.length;
    const sizeStr = UI.formatSize(chars);

    if (infoEl) {
      infoEl.textContent = t("editor_lines_size", { lines: lines, size: sizeStr });
    }

    if (cursorEl) {
      if (this.aceInstance) {
        const pos = this.aceInstance.getCursorPosition();
        cursorEl.textContent = `Ln ${pos.row + 1}, Col ${pos.column + 1}`;
      } else {
        const textarea = document.getElementById("editorTextarea");
        if (textarea) {
          const val = textarea.value.substr(0, textarea.selectionStart);
          const row = val.split("\n").length;
          const col = val.split("\n").pop().length + 1;
          cursorEl.textContent = `Ln ${row}, Col ${col}`;
        }
      }
    }
  },

  setEditorReadOnly(readOnly) {
    if (this.aceInstance) {
      this.aceInstance.setReadOnly(readOnly);
      return;
    }
    const textarea = document.getElementById("editorTextarea");
    if (textarea) textarea.readOnly = readOnly;
  },

  async saveCurrentFile() {
    if (!this.currentFilePath || !this.isDirty || this.isSaving) return;

    const content = this.getContent();
    const savePath = this.currentFilePath;
    const saveEncoding = this.currentFileEncoding;
    const saveNewline = this.currentFileNewline;
    const saveBtn = document.getElementById("editorSaveBtn");
    this.isSaving = true;
    this.setEditorReadOnly(true);

    if (saveBtn) {
      saveBtn.disabled = true;
      saveBtn.innerHTML = `<i class="fa-solid fa-spinner fa-spin"></i> <span>${t("editor_saving")}</span>`;
    }

    try {
      await API.saveFileContent(
        savePath,
        content,
        saveEncoding,
        saveNewline
      );
      this.setDirty(this.getContent() !== content);
      UI.toast(t("editor_saved_toast"), "success");
      App.loadDirectory(AppState.currentPath, false);
    } catch (err) {
      UI.toast(t("editor_save_error", { msg: err.message }), "error");
    } finally {
      this.isSaving = false;
      this.setEditorReadOnly(false);
      if (saveBtn) {
        saveBtn.disabled = false;
        saveBtn.innerHTML = `<i class="fa-solid fa-floppy-disk"></i> <span>${t("editor_save_btn")}</span>`;
      }
    }
  },

  close() {
    if (this.isSaving) {
      UI.toast(t("editor_saving"), "warning");
      return;
    }
    if (this.isDirty) {
      this.promptUnsavedChanges();
      return;
    }
    this.doClose();
  },

  promptUnsavedChanges() {
    const title = document.getElementById("unsavedModalTitle");
    const body = document.getElementById("unsavedChangesBody");
    const discardBtn = document.getElementById("unsavedDiscardBtn");
    const saveBtn = document.getElementById("unsavedSaveBtn");

    if (title) title.textContent = t("unsaved_title");
    if (body) {
      body.textContent = (typeof t === "function" && t("editor_dirty_confirm")) || "Tệp tin có các thay đổi chưa được lưu. Bạn có muốn lưu trước khi đóng không?";
    }
    if (discardBtn) discardBtn.textContent = t("unsaved_discard");
    if (saveBtn) {
      const saveLabel = saveBtn.querySelector("span");
      if (saveLabel) saveLabel.textContent = t("unsaved_save_close");
    }
    if (discardBtn) {
      discardBtn.onclick = () => Editor.discardAndClose();
    }
    if (saveBtn) {
      saveBtn.onclick = () => Editor.saveAndClose();
    }
    UI.openModal("unsavedChangesModal");
  },

  discardAndClose() {
    UI.closeModal("unsavedChangesModal");
    this.isDirty = false;
    this.doClose();
  },

  async saveAndClose() {
    UI.closeModal("unsavedChangesModal");
    if (this.isDirty) {
      await this.saveCurrentFile();
      if (this.isDirty) return;
    }
    this.doClose();
  },

  doClose() {
    this.openRequestSequence += 1;
    this.currentFilePath = null;
    this.currentFileEncoding = "utf-8";
    this.currentFileNewline = "\n";
    this.isDirty = false;
    this.updateFileFormatInfo();
    const runBtn = document.getElementById("editorRunBtn");
    if (runBtn) {
      runBtn.classList.add("hidden");
      runBtn.classList.remove("flex");
    }
    const modal = document.getElementById("editorModal");
    if (modal) modal.classList.remove("show");
  },

  updateRunButton(fileName) {
    const runBtn = document.getElementById("editorRunBtn");
    if (!runBtn) return;
    const scriptConfig = typeof App !== "undefined" && App.getRunnableScriptConfig
      ? App.getRunnableScriptConfig(fileName)
      : null;
    runBtn.classList.toggle("hidden", !scriptConfig);
    runBtn.classList.toggle("flex", Boolean(scriptConfig));
    if (scriptConfig) {
      runBtn.title = t(scriptConfig.labelKey);
    }
  },

  async runCurrentFile() {
    if (!this.currentFilePath) return;
    if (this.isSaving) {
      UI.toast(t("editor_saving"), "warning");
      return;
    }
    if (this.isDirty) {
      await this.saveCurrentFile();
      if (this.isDirty) return;
    }
    if (typeof App !== "undefined" && App.runScriptFile) {
      App.runScriptFile(this.currentFilePath);
    }
  }
};

window.Editor = Editor;
