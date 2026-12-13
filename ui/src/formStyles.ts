// Match the host connection modal's FieldInput and use its live guest theme tokens.
export const formStyles = `
.rs-connection { display:grid; gap:16px; color:var(--text-primary); font-family:var(--font-sans); font-size:14px; }
.rs-connection *, .rs-connection *::before, .rs-connection *::after { box-sizing:border-box; }
.rs-row { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:16px; align-items:start; }
.rs-group { display:grid; gap:10px; min-width:0; margin:0; padding:0; border:0; }
.rs-group legend { padding:0; margin-bottom:8px; color:var(--text-primary); font-size:12px; font-weight:600; }
.rs-field { display:flex; flex-direction:column; gap:4px; min-width:0; }
.rs-label { color:var(--text-muted); font-size:10px; font-weight:600; letter-spacing:.05em; text-transform:uppercase; line-height:15px; }
.rs-connection input, .rs-connection select { display:block; width:100%; min-width:0; height:38px; margin:0; padding:8px 12px; background:var(--bg-base); border:1px solid var(--border-strong); border-radius:var(--radius-md,6px); color:var(--text-primary); font:inherit; line-height:20px; transition:border-color .15s; }
.rs-select { position:relative; min-width:0; }
.rs-select select { -webkit-appearance:none; appearance:none; padding-inline-end:34px; cursor:pointer; text-overflow:ellipsis; }
.rs-select::after { content:""; position:absolute; inset-inline-end:14px; top:50%; width:7px; height:7px; color:var(--text-muted); border:solid currentColor; border-width:0 1.5px 1.5px 0; transform:translateY(-65%) rotate(45deg); pointer-events:none; }
.rs-mode-switch { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:4px; padding:4px; background:var(--bg-base); border:1px solid var(--border-strong); border-radius:var(--radius-md,6px); }
.rs-mode { position:relative; padding:6px 10px; border-radius:4px; color:var(--text-muted); text-align:center; font-weight:500; cursor:pointer; }
.rs-mode:has(input:checked) { background:var(--surface-secondary, var(--bg-elevated)); color:var(--text-primary); }
.rs-mode:has(input:focus-visible) { outline:2px solid var(--border-focus); outline-offset:1px; }
.rs-connection .rs-mode input { position:absolute; width:1px; height:1px; padding:0; opacity:0; }
.rs-connection input::placeholder { color:var(--text-muted); font-style:italic; }
.rs-connection input:focus, .rs-connection select:focus { border-color:var(--border-focus); outline:none; }
.rs-connection input:focus-visible, .rs-connection select:focus-visible, .rs-connection summary:focus-visible, .rs-secret-toggle:focus-visible { outline:2px solid var(--border-focus); outline-offset:2px; }
.rs-secret { position:relative; }
.rs-secret input { padding-right:42px; }
.rs-secret-toggle { position:absolute; right:8px; top:50%; transform:translateY(-50%); display:flex; padding:4px; border:0; background:transparent; color:var(--text-muted); cursor:pointer; }
.rs-secret-toggle:hover { color:var(--text-primary); }
.rs-advanced { border-top:1px solid var(--border-default); padding-top:12px; }
.rs-advanced summary { cursor:pointer; color:var(--text-secondary); font-size:12px; font-weight:500; line-height:20px; }
.rs-advanced-content { display:grid; gap:12px; padding-top:12px; }
.rs-hint { margin:0; color:var(--text-muted); font-size:12px; line-height:18px; }
.rs-limits { grid-template-columns:repeat(3,minmax(0,1fr)); }
.rs-error { color:var(--accent-error); font-size:12px; line-height:18px; }
@media (max-width:560px) { .rs-row, .rs-limits { grid-template-columns:1fr; } }
`;
