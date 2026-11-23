# SPDX-License-Identifier: AGPL-3.0-or-later
"""Static file storage for granian, which serves STATIC_ROOT with one expiry for every file."""

from django.contrib.staticfiles.storage import ManifestStaticFilesStorage


class HashedStaticFilesStorage(ManifestStaticFilesStorage):
    """ManifestStaticFilesStorage without the unhashed copies.

    JavaScript modules import each other by hashed name, so their import statements are rewritten.

    Every remaining file except the manifest has its content hash in the name, so a one-year
    expiry never serves a stale file. A reference that bypasses the static template tag gets a
    404, not an old copy. Django reads the manifest, staticfiles.json, from STATIC_ROOT.
    """

    support_js_module_import_aggregation = True

    def __init__(self, *args, **kwargs):
        # Django rewrites imports in *.js files only, and the modules are *.mjs.
        # The stubs omit Django's private attribute.
        _extension, module_imports = self._js_module_import_aggregation_patterns  # pyright: ignore[reportAttributeAccessIssue]
        self.patterns = (*self.patterns, ("*.mjs", module_imports))
        super().__init__(*args, **kwargs)

    def post_process(self, paths, *args, **options):
        yield from super().post_process(paths, *args, **options)
        # collectstatic passes dry_run as a keyword.
        if options.get("dry_run"):
            return
        for name, hashed_name in self.hashed_files.items():
            if hashed_name != name:
                self.delete(name)
