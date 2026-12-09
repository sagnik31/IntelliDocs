// src/ui/Dropzone.jsx
//
// Where files are dropped or picked. It hands every file to onFiles; the
// caller checks them (record/uploads.js).
import React, { useId, useRef, useState } from "react";
import Icon from "./Icon.jsx";

export default function Dropzone({ onFiles, accept, multiple = true, disabled = false, hint }) {
  const [over, setOver] = useState(false);
  const input = useRef(null);
  const id = useId();

  function take(list) {
    const files = Array.from(list || []);
    if (files.length > 0) onFiles(files);
  }

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        if (!disabled) setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        if (!disabled) take(e.dataTransfer.files);
      }}
      className={`flex flex-col items-center rounded-lg border-2 border-dashed px-4 py-8 text-center ${
        over ? "border-primary bg-info-soft" : "border-line-strong bg-subtle"
      } ${disabled ? "opacity-60" : ""}`}
    >
      <Icon name="upload" className="mb-2 h-6 w-6 text-muted" />
      <p className="text-sm text-fg">
        Drop files here, or{" "}
        <label htmlFor={id} className="cursor-pointer font-medium text-link underline">
          choose files
        </label>
      </p>
      {hint && <p className="mt-1 text-xs text-faint">{hint}</p>}
      <input
        ref={input}
        id={id}
        type="file"
        className="sr-only"
        accept={accept}
        multiple={multiple}
        disabled={disabled}
        onChange={(e) => {
          take(e.target.files);
          e.target.value = "";
        }}
      />
    </div>
  );
}
