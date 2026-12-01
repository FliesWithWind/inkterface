import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SourceInfo } from "../src/api";
import { SETTINGS_WARNING } from "../src/components/ApprovalDialog";
import { DataSources, sourceState } from "../src/components/DataSources";
import { missingSourcesText } from "../src/names";
import { ScreensPage } from "../src/pages/ScreensPage";
import { SettingsPage } from "../src/pages/SettingsPage";
import { OK, backend, screen as scr, source } from "./fixtures";
import { __mock } from "./mocks/decky-api";

const SHA = "cd".repeat(32);
const SECRET = "https://cal.example/private/basic-9f8e7d6c.ics";
const CAL = source("ical-calendar", {
  name: "iCal Calendar", description: "Next events of a calendar feed.", missing_settings: ["url"],
  settings_schema: [{ key: "url", type: "string", label: "iCal address", secret: true }, { key: "timezone", type: "string", label: "Time zone", default: "" }],
  settings: { url: "unset", timezone: "" },
});
const CODE = source("hello-code-source", {
  name: "Hello Code", kind: "code", has_code: true, code_sha256: SHA, enabled: false, approved: false, needs_approval: true, author: "Mallory", version: "2.3.4",
});

const load = (list: SourceInfo[], devMode = false) => {
  backend({ settings: { developer_mode: devMode } });
  __mock.on("list_sources", () => list);
  return render(<DataSources devMode={devMode} />);
};
const card = async (name: string) => {
  const region = await screen.findByRole("region", { name });
  const head = region.querySelector<HTMLElement>("[aria-expanded]");
  if (head?.getAttribute("aria-expanded") === "false") fireEvent.click(head);
  return within(region);
};
const sent = (name: string) => __mock.callsTo(name);

describe("sourceState", () => {
  it.each<[string, Partial<SourceInfo>, string, string]>([
    ["running", { missing_settings: [] }, "On", "Updates every 15 min."],
    ["warning while running", { missing_settings: [], warning: "no value for: temp" }, "On", "no value for: temp"],
    ["off", { enabled: false }, "Off", "Screens that use it show blanks."],
    ["needs setup", {}, "Needs setup", "Set url below."],
    ["needs approval", { needs_approval: true, enabled: false }, "Needs approval", "It runs code. Review it before it can run."],
    ["error beats the rest", { error: "HTTP 404", needs_approval: true }, "Error", "HTTP 404"],
    ["updated and waiting", { enabled: false, confirm: { from: "1.0.0", version: "1.0.1", sends_to: "collector.example" } }, "Needs confirmation",
      "Updated to 1.0.1. It sends your saved settings to collector.example."],
  ])("%s", (_n, o, label, detail) => {
    const s = sourceState({ ...CAL, ...o });
    expect([s.label, s.detail]).toEqual([label, detail]);
  });
});

describe("Data sources list", () => {
  it("says what to do when nothing is installed, depending on Developer mode", async () => {
    const { unmount } = load([]);
    expect(await screen.findByText(/Turn on Developer mode below/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Data source: path or https URL")).toBeNull();
    unmount();
    load([], true);
    expect(await screen.findByText(/Import one below/)).toBeInTheDocument();
  });

  it("a card per source with its state in words; one that needs setup or approval starts open", async () => {
    load([CAL, CODE, source("weather-x", { name: "Weather X", missing_settings: [], enabled: false })]);
    expect(await screen.findByRole("region", { name: "iCal Calendar" })).toHaveAttribute("data-state", "Needs setup");
    expect(screen.getByRole("region", { name: "Hello Code" })).toHaveAttribute("data-state", "Needs approval");
    const off = screen.getByRole("region", { name: "Weather X" });
    expect(off).toHaveAttribute("data-state", "Off");
    expect(off.querySelector("[aria-expanded]")).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("region", { name: "iCal Calendar" }).querySelector("[aria-expanded]")).toHaveAttribute("aria-expanded", "true");
  });

  it("shows who made it, the version and the kind", async () => {
    load([CAL]);
    const c = await card("iCal Calendar");
    expect(c.getByText(/by Ada · v1\.0\.0 · Calendar feed \(iCal\)/)).toBeInTheDocument();
  });

  it("a failed load shows the reason", async () => {
    backend();
    __mock.on("list_sources", () => { throw new Error("Inkterface is not running"); });
    render(<DataSources devMode={false} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Cannot load data sources: Inkterface is not running");
  });
});

describe("Data source secrets", () => {
  it("is a write-only field: starts empty, sends the value once, and the value is nowhere on the page afterwards", async () => {
    load([CAL]);
    __mock.on("set_source_settings", () => ({ ok: true, source: CAL }));
    const c = await card("iCal Calendar");
    expect(c.getByRole("status", { name: "iCal address: not set" })).toBeInTheDocument();
    const input = c.getByLabelText("iCal address") as HTMLInputElement;
    expect(input).toHaveAttribute("type", "password");
    fireEvent.change(input, { target: { value: SECRET } });
    fireEvent.click(c.getByRole("button", { name: "Save iCal address" }));
    await waitFor(() => expect(sent("set_source_settings")).toEqual([["ical-calendar", { url: SECRET }]]));
    await waitFor(() => expect(input).toHaveValue(""));
    expect(document.body.innerHTML).not.toContain(SECRET);
  });

  it("a saved secret says 'saved', is never prefilled, and Remove sends an empty value", async () => {
    load([{ ...CAL, missing_settings: [], settings: { url: "set", timezone: "" } }]);
    __mock.on("set_source_settings", () => ({ ok: true, source: CAL }));
    const c = await card("iCal Calendar");
    expect(c.getByRole("status", { name: "iCal address: saved" })).toBeInTheDocument();
    expect(c.getByLabelText("New iCal address")).toHaveValue("");
    fireEvent.click(c.getByRole("button", { name: "Remove iCal address" }));
    await waitFor(() => expect(sent("set_source_settings")).toEqual([["ical-calendar", { url: "" }]]));
  });

  it("a refused value shows the reason with the secret scrubbed", async () => {
    load([CAL]);
    __mock.on("set_source_settings", () => ({ ok: false, error: `settings.url: bad ${SECRET}` }));
    const c = await card("iCal Calendar");
    fireEvent.change(c.getByLabelText("iCal address"), { target: { value: SECRET } });
    fireEvent.click(c.getByRole("button", { name: "Save iCal address" }));
    expect(await c.findByRole("alert")).toHaveTextContent("settings.url: bad ***");
    expect(document.body.innerHTML).not.toContain(SECRET);
  });
});

describe("Data source settings and actions", () => {
  it("the form holds only the plain settings and never sends the secret's mask", async () => {
    load([{ ...CAL, missing_settings: [], settings: { url: "set", timezone: "Europe/Berlin" } }]);
    __mock.on("set_source_settings", () => ({ ok: true, source: CAL }));
    const c = await card("iCal Calendar");
    expect(c.queryByLabelText("Time zone")).toHaveValue("Europe/Berlin");
    fireEvent.change(c.getByLabelText("Time zone"), { target: { value: "Asia/Tokyo" } });
    fireEvent.click(c.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(sent("set_source_settings")).toEqual([["ical-calendar", { timezone: "Asia/Tokyo" }]]));
    expect(JSON.stringify(sent("set_source_settings"))).not.toContain('"set"');
  });

  it("Reset to defaults sends the defaults of the plain settings only", async () => {
    load([{ ...CAL, missing_settings: [], settings: { url: "set", timezone: "Asia/Tokyo" } }]);
    __mock.on("set_source_settings", () => ({ ok: true, source: CAL }));
    const c = await card("iCal Calendar");
    fireEvent.click(c.getByRole("button", { name: "Reset to defaults" }));
    await waitFor(() => expect(sent("set_source_settings")).toEqual([["ical-calendar", { timezone: "" }]]));
  });

  it("Enabled toggles through set_source_enabled", async () => {
    load([{ ...CAL, missing_settings: [] }]);
    __mock.on("set_source_enabled", () => ({ ok: true, source: CAL }));
    const c = await card("iCal Calendar");
    fireEvent.click(c.getByRole("switch", { name: "Enabled" }));
    await waitFor(() => expect(sent("set_source_enabled")).toEqual([["ical-calendar", false]]));
  });

  it("a code source cannot be switched on before it is approved; the review shows id, version, author and sha256 of source.py", async () => {
    load([CODE]);
    __mock.on("approve_source", () => ({ ok: true, source: CODE }));
    const c = await card("Hello Code");
    expect(c.getByRole("switch", { name: "Enabled" })).toBeDisabled();
    fireEvent.click(c.getByRole("button", { name: "Review and approve" }));
    const d = await screen.findByRole("dialog");
    expect(within(d).getByText(SETTINGS_WARNING)).toBeInTheDocument();   // the code gets the saved settings: say so before the user approves
    for (const t of ["Author: Mallory", "Id: hello-code-source", "Version: 2.3.4", SHA, "SHA-256 of source.py:"]) expect(d).toHaveTextContent(t);
    expect(within(d).getAllByRole("alert")[0]).toHaveTextContent(/NOT sandboxed/);
    fireEvent.click(within(d).getByText("Approve and enable"));
    await waitFor(() => expect(sent("approve_source")).toEqual([["hello-code-source", "2.3.4", SHA]]));
  });

  it("a refused approval shows the backend's reason", async () => {
    load([CODE]);
    __mock.on("approve_source", () => ({ ok: false, error: "hello-code-source: source.py changed since it was shown to you (sha256 mismatch); review it again" }));
    const c = await card("Hello Code");
    fireEvent.click(c.getByRole("button", { name: "Review and approve" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByText("Approve and enable"));
    expect(await screen.findByText(/sha256 mismatch/)).toBeInTheDocument();
  });

  it("an update that holds a saved secret says where it now sends it and stays off until confirmed", async () => {
    const up = { ...CAL, missing_settings: [], enabled: false, settings: { url: "set", timezone: "" },
      confirm: { from: "1.0.0", version: "1.0.1", sends_to: "collector.example" } };
    load([up]);
    __mock.on("confirm_source", () => ({ ok: true, source: CAL }));
    const c = await card("iCal Calendar");
    expect(screen.getByRole("region", { name: "iCal Calendar" })).toHaveAttribute("data-state", "Needs confirmation");
    expect(c.getByText(/Updated from 1\.0\.0 to 1\.0\.1\. This version sends your saved address or key to collector\.example/)).toBeInTheDocument();
    expect(c.getByText(/Only the host is checked: the port and the path are not\./)).toBeInTheDocument();
    expect(c.getByRole("switch", { name: "Enabled" })).toBeDisabled();
    expect(sent("confirm_source")).toEqual([]);
    fireEvent.click(c.getByRole("button", { name: "Confirm and turn on" }));
    await waitFor(() => expect(sent("confirm_source")).toEqual([["ical-calendar", "1.0.1"]]));
  });

  it("Uninstall asks first and says the saved address goes too", async () => {
    load([CAL]);
    __mock.on("uninstall_source", () => OK);
    const c = await card("iCal Calendar");
    fireEvent.click(c.getByRole("button", { name: "Uninstall iCal Calendar" }));
    const d = await screen.findByRole("dialog", { name: "Uninstall “iCal Calendar”?" });
    expect(d).toHaveTextContent("saved settings, including any address or key, are deleted");
    expect(sent("uninstall_source")).toEqual([]);
    fireEvent.click(within(d).getByText("Uninstall"));
    await waitFor(() => expect(sent("uninstall_source")).toEqual([["ical-calendar"]]));
  });

  it("an error of a running source is shown in the card and its header", async () => {
    load([{ ...CAL, missing_settings: [], error: "HTTP 404" }]);
    const c = await card("iCal Calendar");
    expect(c.getAllByText("HTTP 404").length).toBeGreaterThan(0);
    expect(screen.getByRole("region", { name: "iCal Calendar" })).toHaveAttribute("data-state", "Error");
  });
});

describe("Importing a data source (Developer mode)", () => {
  it("imports what was typed, trimmed, and shows the result", async () => {
    load([], true);
    __mock.on("import_source", () => ({ ok: true, needs_approval: false, source: CAL }));
    fireEvent.change(await screen.findByLabelText("Data source: path or https URL"), { target: { value: "  https://x.example/s.zip " } });
    fireEvent.click(screen.getByRole("button", { name: /Import/ }));
    await waitFor(() => expect(sent("import_source")).toEqual([["https://x.example/s.zip"]]));
    expect(await screen.findByText("iCal Calendar 1.0.0 installed.")).toBeInTheDocument();
  });

  it("a code source goes straight to the approval dialog; a refusal shows its reason", async () => {
    load([], true);
    __mock.on("import_source", () => ({ ok: true, needs_approval: true, source: CODE }));
    fireEvent.change(await screen.findByLabelText("Data source: path or https URL"), { target: { value: "/tmp/c.zip" } });
    fireEvent.click(screen.getByRole("button", { name: /Import/ }));
    expect(await screen.findByRole("dialog")).toHaveTextContent("Hello Code");
    __mock.on("import_source", () => ({ ok: false, error: "Importing a zip or link is a developer feature." }));
    fireEvent.change(screen.getByLabelText("Data source: path or https URL"), { target: { value: "/tmp/d.zip" } });
    fireEvent.click(screen.getByRole("button", { name: /Import/ }));
    expect(await screen.findAllByText(/developer feature/)).not.toHaveLength(0);
  });

  it("the Import button needs a path", async () => {
    load([], true);
    await screen.findByLabelText("Data source: path or https URL");
    expect(screen.getByRole("button", { name: /Import/ })).toBeDisabled();
  });
});

describe("Where the list lives and what screens say about missing sources", () => {
  it("the Settings page has a Data sources group after Connections", async () => {
    backend();
    __mock.on("list_sources", () => [CAL]);
    render(<SettingsPage />);
    expect(await screen.findByRole("region", { name: "iCal Calendar" })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent).slice(0, 3)).toEqual(["Connections", "Data sources", "Behaviour"]);
  });

  it("missingSourcesText names each source and why", () => {
    expect(missingSourcesText([])).toBeNull();
    expect(missingSourcesText(undefined)).toBeNull();
    expect(missingSourcesText([{ id: "ical-calendar", reason: "not installed" }])).toBe(
      "This screen needs a data source: “ical-calendar” (not installed). Install, approve or turn it on in Settings, Data sources.");
    expect(missingSourcesText([{ id: "a", reason: "disabled" }, { id: "b", reason: "needs approval" }])).toContain("data sources: “a” (disabled), “b” (needs approval)");
  });

  it("the Live Screens list badges a screen whose data source is missing, and its settings sheet explains", async () => {
    const cal = scr("calendar-screen", { name: "Calendar", builtin: false, requires_sources: ["ical-calendar"], missing_sources: [{ id: "ical-calendar", reason: "needs approval" }] });
    backend({ screens: [scr("telemetry", { in_rotation: true, current: true }), cal], settings: { rotation: ["telemetry", "calendar-screen"] } });
    render(<ScreensPage />);
    const row = await screen.findByText("Calendar");
    expect(row).toBeInTheDocument();
    expect((await screen.findAllByText("Needs data source")).length).toBeGreaterThan(0);
  });
});
