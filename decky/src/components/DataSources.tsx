// Settings > Data sources: the installed data source packages (src/inkterface_core/extsources), one card each, in the Connections look.
// A card says in one line what the source is doing (On / Off / Needs setup / Needs approval / Error). Open, it has Enabled, the approval
// review for a code source, its settings (secrets as write-only SecretFields: the backend only ever says "set" or "unset"), and Uninstall.
// Importing a .zip or link is a developer feature, so that row only exists with Developer mode on.
import { ButtonItem, ConfirmModal, DialogButton, Focusable, PanelSectionRow, TextField, ToggleField, showModal } from "@decky/ui";
import { useState } from "react";
import { FaDatabase, FaDownload } from "react-icons/fa";
import { SettingDef, SettingValue, SourceInfo, approveSource, confirmSource, importSource, listSources, setSourceEnabled, setSourceSettings, uninstallSource } from "../api";
import { useAction, useLoad } from "../hooks";
import { ApprovalDialog } from "./ApprovalDialog";
import { CardState, ConnectionCard } from "./ConnectionCard";
import { SecretField } from "./SecretField";
import { SettingForm } from "./SettingForm";
import { ErrorLine, Note } from "./common";

type Act = ReturnType<typeof useAction>;

const KIND: Record<string, string> = { http_json: "Web API (JSON)", ical: "Calendar feed (iCal)", code: "Runs code" };

/** What the card header says. Errors and approval come first: they are what the user has to act on. */
export function sourceState(s: SourceInfo): CardState {
  if (s.error) return { tone: "error", label: "Error", detail: s.error };
  if (s.confirm) return { tone: "warn", label: "Needs confirmation", detail: `Updated to ${s.confirm.version}. It sends your saved settings to ${s.confirm.sends_to}.` };
  if (s.needs_approval) return { tone: "warn", label: "Needs approval", detail: "It runs code. Review it before it can run." };
  if (!s.enabled) return { tone: "muted", label: "Off", detail: "Screens that use it show blanks." };
  if (s.missing_settings.length > 0) return { tone: "warn", label: "Needs setup", detail: `Set ${s.missing_settings.join(", ")} below.` };
  return { tone: "ok", label: "On", detail: s.warning ?? `Updates every ${s.interval ? Math.round(s.interval / 60) : "?"} min.` };
}

function SourceCard({ s, act, open, onToggle }: { s: SourceInfo; act: Act; open: boolean; onToggle: () => void }) {
  const secrets = s.settings_schema.filter((d) => d.secret);
  const plain = s.settings_schema.filter((d) => !d.secret) as SettingDef[];
  const plainKeys = new Set(plain.map((d) => d.key));
  const plainValues = Object.fromEntries(plain.map((d) => [d.key, s.settings[d.key]])) as Record<string, SettingValue>;
  // "Reset to defaults" sends {}: for a source that means the defaults of the plain settings. Secrets are never part of this form.
  const save = (id: string, draft: Record<string, SettingValue>) => {
    const patch = Object.keys(draft).length > 0 ? draft : Object.fromEntries(plain.map((d) => [d.key, d.default]));
    return setSourceSettings(id, Object.fromEntries(Object.entries(patch).filter(([k]) => plainKeys.has(k))));
  };
  const review = () =>
    showModal(<ApprovalDialog pkg={s} file="source.py" onApprove={(p) => { void act.run(approveSource(p.id, p.version, p.code_sha256 ?? "")); }} />);
  const uninstall = () =>
    showModal(
      <ConfirmModal
        strTitle={`Uninstall “${s.name}”?`}
        strDescription="Its saved settings, including any address or key, are deleted too. Screens that use it show blanks until you install it again."
        strOKButtonText="Uninstall"
        bDestructiveWarning
        onOK={() => { void act.run(uninstallSource(s.id)); }}
      />,
    );
  return (
    <ConnectionCard title={s.name} icon={<FaDatabase />} state={sourceState(s)} open={open} onToggle={onToggle}>
      <Note>{`${s.description ? `${s.description}\n` : ""}by ${s.author} · v${s.version} · ${s.kind ? KIND[s.kind] : "broken package"}`}</Note>
      <ErrorLine error={s.error} />
      {s.warning && !s.error && <Note>{s.warning}</Note>}
      <ToggleField
        label="Enabled"
        description={s.needs_approval ? "Approve the code first." : s.confirm ? "Confirm the update first." : "Off stops fetching and removes its values from the screens."}
        checked={s.enabled}
        disabled={act.busy || s.needs_approval || s.confirm !== null || s.kind === null}
        onChange={(v) => { void act.run(setSourceEnabled(s.id, v)); }}
      />
      {s.needs_approval && <ButtonItem layout="below" disabled={act.busy} onClick={review}>Review and approve</ButtonItem>}
      {s.confirm && (
        <>
          <Note>{`Updated from ${s.confirm.from} to ${s.confirm.version}. This version sends your saved address or key to ${s.confirm.sends_to}. Only the host is checked: the port and the path are not. It stays off until you confirm that this is right.`}</Note>
          <ButtonItem layout="below" disabled={act.busy} onClick={() => { void act.run(confirmSource(s.id, s.confirm!.version)); }}>Confirm and turn on</ButtonItem>
        </>
      )}
      {plain.length > 0 && <SettingForm screenId={s.id} schema={plain} values={plainValues} onSave={save} savedNote="Saved. The source uses it from its next update." />}
      {secrets.map((d) => (
        <SecretField
          key={d.key}
          label={d.label ?? d.key}
          isSet={s.settings[d.key] === "set"}
          hint="Stored on this device. It is never shown again."
          onSave={(v) => setSourceSettings(s.id, { [d.key]: v })}
          onRemove={() => setSourceSettings(s.id, { [d.key]: "" })}
        />
      ))}
      <ButtonItem layout="below" disabled={act.busy} onClick={uninstall}>{`Uninstall ${s.name}`}</ButtonItem>
    </ConnectionCard>
  );
}

export function DataSources({ devMode }: { devMode: boolean }) {
  const sources = useLoad(listSources, ["sources_changed"]);
  const act = useAction();
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [path, setPath] = useState("");
  const [info, setInfo] = useState<string | null>(null);

  const doImport = async () => {
    setInfo(null);
    const r = await act.run(importSource(path.trim()));
    if (!r.ok) return;
    setPath("");
    setOpen((o) => ({ ...o, [r.source.id]: true }));
    sources.reload();
    if (r.needs_approval) showModal(<ApprovalDialog pkg={r.source} file="source.py" onApprove={(p) => { void act.run(approveSource(p.id, p.version, p.code_sha256 ?? "")); }} />);
    else setInfo(`${r.source.name} ${r.source.version} installed.`);
  };

  const list = sources.data ?? [];
  return (
    <>
      <ErrorLine error={sources.error ? `Cannot load data sources: ${sources.error}` : null} />
      <ErrorLine error={act.error} />
      {info && <Note>{info}</Note>}
      {sources.data && list.length === 0 && (
        <Note>{devMode ? "No data sources installed. Import one below." : "No data sources installed. Turn on Developer mode below to import one from a .zip or a link."}</Note>
      )}
      {list.map((s) => (
        <SourceCard
          key={s.id}
          s={s}
          act={act}
          open={open[s.id] ?? (s.needs_approval || !!s.confirm || s.missing_settings.length > 0 || !!s.error)}
          onToggle={() => setOpen((o) => ({ ...o, [s.id]: !(o[s.id] ?? (s.needs_approval || !!s.confirm || s.missing_settings.length > 0 || !!s.error)) }))}
        />
      ))}
      {devMode && (
        <PanelSectionRow>
          <Focusable className="ink-bar ink-inst-imp" flow-children="horizontal">
            <div className="ink-inst-field">
              <TextField label="Data source: path or https URL" value={path} onChange={(e) => setPath(e.target.value)} />
            </div>
            <DialogButton className="ink-btn" disabled={act.busy || path.trim() === ""} onClick={doImport}>
              <FaDownload aria-hidden="true" /> Import
            </DialogButton>
          </Focusable>
        </PanelSectionRow>
      )}
    </>
  );
}
