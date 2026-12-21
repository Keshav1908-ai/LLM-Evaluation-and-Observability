"use client";

import Editor, { loader, type OnMount } from "@monaco-editor/react";
import { useTheme } from "next-themes";
import * as React from "react";

import { Skeleton } from "@/components/ui/primitives";

// Monaco is served from /monaco (copied from node_modules by scripts/sync-monaco.mjs): no CDN at runtime.
loader.config({ paths: { vs: "/monaco/vs" } });

let themesDefined = false;
function defineThemes(monaco: Parameters<OnMount>[1]) {
  if (themesDefined) return;
  themesDefined = true;
  monaco.editor.defineTheme("llminsight-dark", {
    base: "vs-dark",
    inherit: true,
    rules: [{ token: "variable", foreground: "a99cff", fontStyle: "bold" }],
    colors: {
      "editor.background": "#10121a",
      "editor.lineHighlightBackground": "#171a24",
      "editorLineNumber.foreground": "#4d5366",
      "editorGutter.background": "#10121a",
      "editor.selectionBackground": "#7b6ef640",
      "editorCursor.foreground": "#e7e9f0",
    },
  });
  monaco.editor.defineTheme("llminsight-light", {
    base: "vs",
    inherit: true,
    rules: [{ token: "variable", foreground: "5a4be0", fontStyle: "bold" }],
    colors: { "editor.background": "#ffffff", "editor.lineHighlightBackground": "#f5f6f9", "editorLineNumber.foreground": "#9aa0b2" },
  });
  // Prompt templates: highlight {{variables}} on top of plain text.
  monaco.languages.register({ id: "prompt" });
  monaco.languages.setMonarchTokensProvider("prompt", { tokenizer: { root: [[/\{\{\s*[A-Za-z_][\w.]*\s*\}\}/, "variable"]] } });
}

export function CodeEditor({
  value,
  onChange,
  language = "prompt",
  height = 220,
  readOnly,
  ariaLabel,
}: {
  value: string;
  onChange?: (v: string) => void;
  language?: string;
  height?: number | string;
  readOnly?: boolean;
  ariaLabel: string;
}) {
  const { resolvedTheme } = useTheme();
  return (
    <div className="overflow-hidden rounded-md border border-line-strong focus-within:border-accent">
      <Editor
        height={height}
        language={language}
        value={value}
        onChange={(v) => onChange?.(v ?? "")}
        theme={resolvedTheme === "light" ? "llminsight-light" : "llminsight-dark"}
        beforeMount={defineThemes}
        loading={<Skeleton className="h-full w-full rounded-none" />}
        options={{
          readOnly,
          ariaLabel,
          minimap: { enabled: false },
          wordWrap: "on",
          lineNumbers: "on",
          lineNumbersMinChars: 3,
          folding: false,
          fontFamily: "var(--font-geist-mono), ui-monospace, monospace",
          fontSize: 13,
          lineHeight: 20,
          scrollBeyondLastLine: false,
          renderLineHighlight: readOnly ? "none" : "line",
          padding: { top: 8, bottom: 8 },
          tabSize: 2,
          automaticLayout: true,
          scrollbar: { alwaysConsumeMouseWheel: false },
          overviewRulerLanes: 0,
          guides: { indentation: false },
          quickSuggestions: false,
          contextmenu: false,
        }}
      />
    </div>
  );
}
