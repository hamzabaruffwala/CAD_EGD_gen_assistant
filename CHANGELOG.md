# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/) (pre-1.0: minor versions may break things).

## [Unreleased]

### Added
- CAD-neutral core model (`Vec3`, `BBox`, `Occurrence`, `Assembly`, `PartProps`) in SI units.
- BOM rules: opposite-hand (`_mir`) parts merged, reference parts excluded, fastener rows appended.
- `cad-egd.yaml` project file with validation and output profiles (`plain`, `report-a4`).
- Fake YAML-backed CAD adapter for tests, CI and trying the tool without a licence.
- Solid Edge adapter: part properties through `SolidEdge.FileProperties` (assembly reading in M1).
- `cad-egd check | props | bom | inspect` commands; `props` is a dry run unless `--apply` is given.
- Synthetic sample project, tests, and CI on Linux and Windows.
- Documentation: architecture, roadmap, Solid Edge API pitfalls.
- Community and security files: contributing guide, code of conduct, security policy, support page, issue and
  discussion forms, pull request template, code owners and Dependabot configuration.
