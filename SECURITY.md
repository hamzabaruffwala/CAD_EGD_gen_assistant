# Security Policy

## Supported versions

The project is pre-1.0. Security fixes are made on `main` and in the latest release only.

## Reporting a vulnerability

**Please do not report security problems in public issues, discussions or pull requests.**

Report them privately through GitHub's private vulnerability reporting:
[**Report a vulnerability**](https://github.com/hamzabaruffwala/CAD_EGD_gen_assistant/security/advisories/new)
(Security tab → *Report a vulnerability*).

Please include:

* what the problem is and where it is (file, command, component);
* steps or a minimal project file that reproduces it;
* the impact you expect (for example, code execution, file overwrite, data exposure);
* versions of this package, Python, Windows and your CAD program, if relevant.

You can expect an acknowledgement within 7 days and a first assessment within 14 days. Once a fix is ready, a
security advisory is published and you are credited unless you prefer otherwise.

## Scope

In scope:

* the Python package and the `cad-egd` command, including how they read project files and write CAD files;
* the MCP server and the cloud-to-PC job bridge when they arrive (M4). The bridge runs jobs on a computer with
  a CAD licence, so anything that lets an untrusted party run commands or reach files outside the intended
  folders is treated as critical;
* the project's GitHub Actions workflows and release process.

Out of scope:

* vulnerabilities in Solid Edge, SolidWorks or other CAD programs themselves: report those to the vendor;
* problems that need an attacker to already control the user's computer or CAD session.

## Design principles

* Commands that change files are dry runs unless `--apply` is given, and report every change.
* The tool does not need network access to work on local CAD files.
* Project files are parsed with YAML *safe* loading; they are data, never code.
