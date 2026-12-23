import type { components } from "./api.gen";

// The wire shapes of the Engine's routes, named once from the Engine's
// generated OpenAPI types. Nothing here is declared by hand.
type Schemas = components["schemas"];

export type BlockState = Schemas["BlockState"];
export type BlockInfo = Schemas["BlockInfo"];
export type Cursor = Schemas["Cursor"];
export type ExportFormat = Schemas["ExportNarrationRequest"]["format"];
export type NarrationSummary = Schemas["NarrationSummary"];
export type StreamMessage = Schemas["StreamMessage"];
export type Word = Schemas["Word"];

// `GET /models`: every Catalog entry as the picker renders it, with what a
// fresh install narrates with here. An entry's `state` is what the local
// store holds: `installed` is verified and promoted, or it is `available`
// (ADR 0003); a download in flight is the webview's to know.
export type Catalog = Schemas["ModelListing"];
export type CatalogEntry = Schemas["ListedModel"];
export type CatalogVoice = Schemas["ListedVoice"];
export type CatalogLicense = Schemas["LicenceTerms"];
export type ReferenceLicense = Schemas["ReferenceLicence"];
export type ModelState = Schemas["ModelState"];
// One dial an entry declares, the bounds a number dial takes, and the values
// a Voice's saved Overrides hold.
export type Control = Schemas["Control"];
export type ControlRange = Schemas["Range"];
export type ControlValue = Schemas["ControlValue"];
export type Overrides = Schemas["Overrides"];

// The model pull stream: one progress snapshot at a time, then done or failed.
// A failure's `code` is read as any string, so a code a newer Engine adds
// reaches `describeDownloadRetry`'s `default:` arm.
export type PullProgress = Schemas["Progress"];
export type PullFailure = Omit<Schemas["Failure"], "code"> & { code: string };

// Everything the reader has chosen, in one resource (`/settings`). A reply
// carries `diskUsage` only when the request asked the Engine to measure.
export type Settings = Schemas["Settings"];
export type SettingsApplied = Schemas["SettingsApplied"];
export type DiskUsage = Schemas["DiskUsage"];
// A PATCH body the Engine takes: any subset of the settings. The Engine
// refuses a `null` for every field but `keepAudioDays`, which is the one
// whose stored value can be `null` (Never), so the stored shape says it.
export type SettingsChange = Partial<Omit<Settings, "version" | "revision" | "diskUsage">>;
