import reactHooks from "eslint-plugin-react-hooks";
import { defineConfig, globalIgnores } from "eslint/config";
import tseslint from "typescript-eslint";

export default defineConfig(
  globalIgnores(["dist", "coverage", "playwright-report", "test-results"]),
  tseslint.configs.strictTypeChecked,
  {
    languageOptions: {
      parserOptions: {
        projectService: true,
        tsconfigRootDir: import.meta.dirname,
      },
    },
  },
  reactHooks.configs.flat.recommended,
  {
    rules: {
      eqeqeq: "error",
      "no-debugger": "error",
      // Browser console output can leak PHI (AGENTS.md rule 5).
      "no-console": "error",
      // Model or document HTML must never be rendered unsanitized (CODING_STANDARDS §5).
      "no-restricted-syntax": [
        "error",
        {
          selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
          message:
            "Rendering raw HTML is not allowed; use the shared sanitizing component.",
        },
      ],
    },
  },
  // Plain JS files (this config) are outside tsconfig, so skip type-aware rules for them.
  { files: ["**/*.js"], extends: [tseslint.configs.disableTypeChecked] },
);
