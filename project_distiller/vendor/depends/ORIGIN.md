# Depends CLI vendored asset

- Upstream: https://github.com/multilang-depends/depends
- Version: `v0.9.7`
- Release asset: `depends-0.9.7-package-20221104a.zip`
- Release URL: https://github.com/multilang-depends/depends/releases/download/v0.9.7/depends-0.9.7-package-20221104a.zip
- Release archive SHA-256: `b40eb8773429ac406796db4ea6d55f927a3d2fe25c8a78dedf3631cc9c9b0b25`
- Extracted upstream file: `depends-0.9.7/depends.jar`
- Vendored file: `depends-0.9.7.jar`

The JAR is copied without modification from the official GitHub release. The
top-level `LICENSE` is the MIT license shipped in that release. The `licenses/`
directory contains the three third-party license files published by upstream at
the same `v0.9.7` tag.

Verify the vendored files from this directory with:

```sh
shasum -a 256 -c SHA256SUMS
```

Run the CLI with a Java runtime (Java 17 is verified in this workspace):

```sh
java -jar depends-0.9.7.jar --help
```

Depends is a static source analyzer. A zero exit code is not sufficient proof
of a valid analysis: callers must also check that both requested JSON outputs
exist, parse successfully, and contain project entities.
