# SPDX-License-Identifier: AGPL-3.0-or-later
"""Static file storage: servestatic's compressed manifest storage for native JavaScript modules."""

from servestatic.storage import CompressedManifestStaticFilesStorage


class HashedStaticFilesStorage(CompressedManifestStaticFilesStorage):
    """Rewrites import statements in *.mjs modules to hashed names.

    JavaScript modules import each other by hashed name. servestatic compresses the rewritten
    files, and SERVESTATIC_KEEP_ONLY_HASHED_FILES removes the unhashed copies.
    """

    support_js_module_import_aggregation = True

    def __init__(self, *args, **kwargs):
        # Django rewrites imports in *.js files only, and the modules are *.mjs.
        # The stubs omit Django's private attribute.
        _extension, module_imports = self._js_module_import_aggregation_patterns  # ty: ignore[missing-attribute]
        self.patterns = (*self.patterns, ("*.mjs", module_imports))
        super().__init__(*args, **kwargs)
