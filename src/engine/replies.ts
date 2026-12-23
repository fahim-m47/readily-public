import type { Connection, EngineConfig, EngineStatus, UpdateStatus } from "./types";
import type {
  Catalog,
  CatalogEntry,
  CatalogLicense,
  CatalogVoice,
  Control,
  ControlRange,
  DiskUsage,
  ModelState,
  Overrides,
  PullFailure,
  PullProgress,
  ReferenceLicense,
  Settings,
  SettingsApplied,
} from "./wire";

// `provisioning` is its own beat because it is the multi-minute one; a
// `restarting` supervisor is retrying after a death, which is worth saying
// out loud too. Everything else on the way up is an ordinary launch.
export const starting = (status: EngineStatus): Connection => {
  if (status.state === "provisioning") {
    return { state: "starting", detail: "provisioning", note: status.note };
  }
  const detail = status.state === "restarting" ? "restarting" : "launching";
  return { state: "starting", detail };
};

// The guards every Engine reply passes where it enters the webview.
export const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const isNumber = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const isRange = (value: unknown): value is ControlRange => isObject(value) &&
  isNumber(value["min"]) && (value["max"] === null || isNumber(value["max"])) && typeof value["minExclusive"] === "boolean";
const isNumericControl = (value: Record<string, unknown>) =>
  isRange(value["hardRange"]) &&
  (value["recommendedRange"] === null || isRange(value["recommendedRange"])) &&
  typeof value["nullable"] === "boolean";
const isControl = (value: unknown): value is Control => {
  if (!isObject(value)) return false;
  if (typeof value["label"] !== "string" || typeof value["unit"] !== "string" || typeof value["description"] !== "string") return false;
  switch (value["kind"]) {
    case "boolean": return true;
    case "choice": return Array.isArray(value["choices"]) && value["choices"].every((choice: unknown) => typeof choice === "string");
    case "number":
    case "integer": return isNumericControl(value);
    default: return false;
  }
};
const isControlSchema = (value: unknown): value is Record<string, Control> =>
  isObject(value) && Object.values(value).every(isControl);
// The values one Voice's Overrides hold, each a value some control can take.
const isOverrides = (value: unknown): value is Overrides => isObject(value) && Object.values(value).every(
  (item) => item === null || typeof item === "boolean" || typeof item === "string" || isNumber(item),
);

const isAttribution = (value: unknown): value is CatalogLicense["attribution"] =>
  value === null ||
  (isObject(value) &&
    typeof value["creator"] === "string" &&
    typeof value["copyrightNotice"] === "string" &&
    typeof value["source"] === "string" &&
    typeof value["warrantyNotice"] === "string" &&
    typeof value["modified"] === "boolean");

const isCatalogLicense = (value: unknown): value is CatalogLicense =>
  isObject(value) &&
  typeof value["id"] === "string" &&
  typeof value["name"] === "string" &&
  typeof value["bindsReader"] === "boolean" &&
  (value["credit"] === null || typeof value["credit"] === "string") &&
  isAttribution(value["attribution"]) &&
  typeof value["text"] === "string";

const isReferenceClip = (value: unknown): value is ReferenceLicense["clips"][number] =>
  isObject(value) &&
  typeof value["voice"] === "string" &&
  typeof value["creator"] === "string" &&
  typeof value["copyrightNotice"] === "string" &&
  typeof value["source"] === "string" &&
  typeof value["modified"] === "boolean";

const isReferenceLicense = (value: unknown): value is ReferenceLicense =>
  isObject(value) &&
  typeof value["id"] === "string" &&
  typeof value["name"] === "string" &&
  typeof value["text"] === "string" &&
  typeof value["warrantyNotice"] === "string" &&
  Array.isArray(value["clips"]) &&
  value["clips"].every(isReferenceClip);

const isModelState = (state: unknown): state is ModelState => {
  if (!isObject(state)) return false;
  return state["kind"] === "available"
    ? typeof state["bytes"] === "number"
    : state["kind"] === "installed" && typeof state["diskBytes"] === "number";
};

const isVoice = (voice: unknown): voice is CatalogVoice =>
  isObject(voice) &&
  typeof voice["id"] === "string" &&
  typeof voice["name"] === "string" &&
  typeof voice["language"] === "string" &&
  (voice["preview"] === null || typeof voice["preview"] === "string");

// What the picker renders of an entry, and what a Narration plays at.
const isEntryFacts = (entry: Record<string, unknown>) =>
  typeof entry["name"] === "string" &&
  (entry["tier"] === "instant" || entry["tier"] === "expressive") &&
  typeof entry["defaultVoiceId"] === "string" &&
  typeof entry["runsHere"] === "boolean" &&
  typeof entry["sampleRate"] === "number" &&
  typeof entry["ramClassGb"] === "number";

const isLicensed = (entry: Record<string, unknown>) =>
  Array.isArray(entry["referenceLicenses"]) &&
  entry["referenceLicenses"].every(isReferenceLicense) &&
  isCatalogLicense(entry["licenseTerms"]);

// The one check of `GET /models` where it enters the webview, typed by the
// Engine's own `ModelListing`: the facts the shell renders or narrates with
// are each present, so a malformed entry is refused rather than shown with
// a blank dial or an `undefined` Voice.
const isListedModel = (entry: unknown): entry is CatalogEntry =>
  isObject(entry) &&
  typeof entry["id"] === "string" &&
  isEntryFacts(entry) &&
  isControlSchema(entry["parameters"]) &&
  isOverrides(entry["presets"]) &&
  isLicensed(entry) &&
  isModelState(entry["state"]) &&
  Array.isArray(entry["voices"]) &&
  entry["voices"].every(isVoice);

export const isCatalog = (body: unknown): body is Catalog =>
  isObject(body) &&
  typeof body["defaultModelId"] === "string" &&
  (body["defaultFastModelId"] === null || typeof body["defaultFastModelId"] === "string") &&
  Array.isArray(body["models"]) &&
  body["models"].every(isListedModel);

// What the supervisor's commands answer with, checked where it enters the
// webview so a shape this app does not know is an error, not a guess.
export const isEngineStatus = (value: unknown): value is EngineStatus => {
  if (!isObject(value)) return false;
  switch (value["state"]) {
    case "provisioning":
      return value["note"] === null || typeof value["note"] === "string";
    case "starting":
      return typeof value["attempt"] === "number";
    case "ready":
      return typeof value["port"] === "number";
    case "restarting":
      return typeof value["attempt"] === "number" && typeof value["retryInMs"] === "number";
    case "failed":
      return typeof value["reason"] === "string";
    default:
      return false;
  }
};

export const isEngineConfig = (value: unknown): value is EngineConfig =>
  isObject(value) && typeof value["port"] === "number" && typeof value["token"] === "string";

const isNullableNotes = (value: unknown) => value === null || typeof value === "string";

export const isUpdateStatus = (value: unknown): value is UpdateStatus => {
  if (!isObject(value)) return false;
  switch (value["state"]) {
    case "idle":
    case "installing":
      return true;
    case "available":
    case "announced":
      return typeof value["version"] === "string" && isNullableNotes(value["notes"]);
    case "failed":
      return typeof value["reason"] === "string" && typeof value["untouched"] === "boolean";
    default:
      return false;
  }
};

export const isPullProgress = (data: unknown): data is PullProgress =>
  isObject(data) &&
  (data["phase"] === "downloading" || data["phase"] === "verifying") &&
  typeof data["receivedBytes"] === "number" &&
  typeof data["totalBytes"] === "number";

export const isPullFailure = (data: unknown): data is PullFailure =>
  isObject(data) && typeof data["code"] === "string" && typeof data["message"] === "string";

const isDiskUsage = (value: unknown): value is DiskUsage =>
  isObject(value) && typeof value["modelsBytes"] === "number" && typeof value["audioBytes"] === "number";

const isOverridesByVoice = (value: unknown) =>
  isObject(value) &&
  Object.values(value).every((byVoice) => isObject(byVoice) && Object.values(byVoice).every(isOverrides));

const isRetention = (body: Record<string, unknown>) =>
  typeof body["audioBudgetBytes"] === "number" &&
  (body["keepAudioDays"] === null || typeof body["keepAudioDays"] === "number") &&
  (body["diskUsage"] === null || isDiskUsage(body["diskUsage"]));

// `/settings` past the version gate. Every field here is rendered, as a name
// or as a number, and a missing one would be `NaN GB` or two `undefined`s
// either side of a separator rather than nothing.
export const isSettings = (body: unknown): body is Settings =>
  isObject(body) &&
  typeof body["revision"] === "string" &&
  typeof body["modelId"] === "string" &&
  typeof body["voiceId"] === "string" &&
  typeof body["speed"] === "number" &&
  Number.isFinite(body["speed"]) &&
  isRetention(body) &&
  isOverridesByVoice(body["overrides"]);

// A PATCH's reply: the settings after the change, plus the audio applying it removed.
export const isSettingsApplied = (body: unknown): body is SettingsApplied =>
  isObject(body) && typeof body["evictedBytes"] === "number" && isSettings(body);

// The Engine's `409 settings_changed`: a settings change built on settings it
// has since replaced, so nothing was written. `changeSettings` answers it as
// `"stale"`.
export class SettingsChanged extends Error {}

// The Engine's own sentence for a response that is not OK, else the status.
export const responseError = async (response: Response) => {
  try {
    const body: unknown = await response.json();
    const error = isObject(body) ? body["error"] : undefined;
    if (isObject(error) && error["version"] === 1 && typeof error["message"] === "string") {
      return error["code"] === "settings_changed" ? new SettingsChanged(error["message"]) : new Error(error["message"]);
    }
  } catch {
    // Fall through to the status-only message when the body is not v1 JSON.
  }
  return new Error(`The Engine request failed (${String(response.status)}).`);
};

// Every settings reply the shell reads is version-gated: a shell that
// rendered a shape it did not recognise would be inventing the parts it
// failed to understand. Past the gate each caller checks the fields it reads;
// `docs/wire.md` is the contract.
export const readVersioned = async (response: Response) => {
  if (!response.ok) throw await responseError(response);
  const body: unknown = await response.json();
  if (!isObject(body) || body["version"] !== 1) {
    throw new Error("The Engine sent a reply this app cannot read.");
  }
  return body;
};
