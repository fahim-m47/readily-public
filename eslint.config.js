import js from "@eslint/js";
import { defineConfig, globalIgnores } from "eslint/config";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import globals from "globals";
import tseslint from "typescript-eslint";

const only = (names, where) =>
  names.map((name) => ({ name, message: `${name} belongs to ${where}.` }));
const webAudio = only(
  ["AudioContext", "OfflineAudioContext", "webkitAudioContext", "Audio"],
  "the player (src/player) and useAudition.ts",
);
const network = only(
  ["fetch", "EventSource", "WebSocket", "XMLHttpRequest"],
  "the Engine client (src/engine), not a component",
);

// Two rule sets cover every .ts and .tsx file: `app` for everything that is not
// a test, and `test` for *.test.{ts,tsx}.
const strictRules = {
  // A comment cannot switch a rule off here: fix the code or loosen the rule.
  linterOptions: { noInlineConfig: true },
  languageOptions: {
    parserOptions: {
      projectService: true,
      tsconfigRootDir: import.meta.dirname,
    },
  },
};

// The rules that catch real mistakes. Both rule sets carry them.
const mistakeRules = {
  "@typescript-eslint/switch-exhaustiveness-check": "error",
  "@typescript-eslint/no-floating-promises": "error",
  "@typescript-eslint/no-unnecessary-condition": "error",
  "@typescript-eslint/consistent-type-assertions": [
    "error",
    { assertionStyle: "never" },
  ],
  "@typescript-eslint/ban-ts-comment": [
    "error",
    { "ts-expect-error": "allow-with-description", minimumDescriptionLength: 10 },
  ],
  "@typescript-eslint/no-unused-vars": ["error", { argsIgnorePattern: "^_" }],
  "@typescript-eslint/dot-notation": ["error", { allowIndexSignaturePropertyAccess: true }],
};

// App files: the full strict and stylistic presets plus the size caps.
const app = {
  ...strictRules,
  extends: [tseslint.configs.strictTypeChecked, tseslint.configs.stylisticTypeChecked],
  rules: {
    ...mistakeRules,
    "max-lines": ["error", { max: 400, skipBlankLines: true, skipComments: true }],
    "max-lines-per-function": ["error", { max: 60, skipBlankLines: true, skipComments: true }],
    complexity: ["error", 10],
  },
};

// Test files: the strict preset, which carries no-explicit-any, the no-unsafe-*
// family, no-misused-promises and the type-assertion ban, without the stylistic
// preset. See the off block below for what is dropped and why.
const test = {
  ...strictRules,
  extends: [tseslint.configs.strictTypeChecked],
  rules: mistakeRules,
};

// Functions the size caps cannot be met in without an artificial split, by file.
// This list may only shrink: split a function, then delete its file here.
// Never add a file. Sizes are lines/complexity of the worst function in the file.
const overCap = [
  "scripts/mac-check/page.ts", // run 74 lines; main cx 14
  "src/App.tsx", // App 327 lines, cx 85
  "src/shell/CatalogEntryRow.tsx", // 123 lines, cx 13
  "src/shell/Composer.tsx", // 182 lines
  "src/shell/Dials.tsx", // Dial 113 lines, cx 19
  "src/shell/FirstRunScreen.tsx", // 66 lines
  "src/shell/HistoryRows.tsx", // 73 lines
  "src/shell/LicenceView.tsx", // 82 lines
  "src/shell/ModelMenu.tsx", // 159 lines, cx 21; inner 78 lines, cx 14
  "src/shell/PlayerBar.tsx", // 175 lines, cx 45
  "src/shell/SettingsSheet.tsx", // 113 lines
  "src/shell/StopPrompt.tsx", // 66 lines
  "src/shell/UpdatePrompt.tsx", // 113 lines, cx 15
  "src/shell/VoiceCarousel.tsx", // 102 lines, cx 12
  "src/shell/firstrun.ts", // 97 lines, cx 23
  "src/shell/formats/blockText.ts", // cx 32 and 13
  "src/shell/formats/docx.ts", // cx 14
  "src/shell/formats/epub.ts", // 62 lines, cx 19
  "src/shell/formats/pdf.ts", // cx 12
  "src/shell/formats/unzip.ts", // cx 19
  "src/shell/importSource.ts", // cx 15
  "src/shell/orb/createVoiceOrb.ts", // 104 lines
  "src/shell/useAudition.ts", // 66 lines
  "src/shell/useFirstRun.ts", // cx 28
  "src/shell/useNarration.ts", // 200 lines, cx 12
  "src/shell/useRetention.ts", // 100 lines
  "src/shell/useUpdate.ts", // 67 lines
];

export default defineConfig([
  globalIgnores(["dist", "src-tauri/target", "src/engine/api.gen.ts", "**/.venv"]),
  {
    files: ["**/*.{ts,tsx}"],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat["recommended-latest"],
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
  },
  { ...app, files: ["src/**/*.{ts,tsx}", "scripts/**/*.ts", "vite.config.ts"], ignores: ["**/*.test.{ts,tsx}"] },
  { ...test, files: ["**/*.test.{ts,tsx}"] },
  { files: overCap, rules: { "max-lines-per-function": "off", complexity: "off" } },
  {
    // Import direction. Only the player and the audition hook touch Web Audio,
    // and a component reaches the Engine through the client it is given, so a
    // Block cannot be played, or fetched, from a place nobody is watching.
    files: ["src/**/*.{ts,tsx}"],
    ignores: ["src/player/**", "src/shell/useAudition.ts", "**/*.test.{ts,tsx}"],
    rules: { "no-restricted-globals": ["error", ...webAudio] },
  },
  {
    files: ["src/**/*.tsx"],
    ignores: ["**/*.test.tsx", "src/shell/useAudition.ts"],
    rules: { "no-restricted-globals": ["error", ...webAudio, ...network] },
  },
  {
    // Tests keep the rules that catch mistakes and drop the ones about taste: a
    // test is a list of scenarios, so its length and branching are not a smell,
    // fixtures lean on empty callbacks and template strings of any value, and
    // async stubs need not await.
    files: ["**/*.test.{ts,tsx}"],
    rules: {
      "max-lines-per-function": "off",
      "max-lines": "off",
      complexity: "off",
      "@typescript-eslint/no-confusing-void-expression": "off",
      "@typescript-eslint/require-await": "off",
      "@typescript-eslint/no-empty-function": "off",
      "@typescript-eslint/restrict-template-expressions": "off",
      // A test patches or spies on a method, which is the point, and reads it off the prototype.
      "@typescript-eslint/unbound-method": "off",
      // Tauri rejects an invoke with a bare string, and a test says so by doing the same.
      "@typescript-eslint/only-throw-error": "off",
      "@typescript-eslint/prefer-promise-reject-errors": "off",
    },
  },
]);
