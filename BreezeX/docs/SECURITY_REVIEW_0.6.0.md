# BreezeX 0.6.0 pre-publication review

No apparent live credentials, personal filesystem paths, account exports, cached data or private strategy files were found in the reviewed packages. This is a targeted static review, not a guarantee of secret absence.

## Evidence

- Verified the existing dist wheel against its local SHA-256 file. It lacks the new author and README metadata. Rebuild before publishing.
- Built a wheel (39 files) and source archive (44 files) in a temporary staging directory from breezex, README.md, pyproject.toml and root test modules. All 35 package modules matched the workspace byte for byte. Other entries were packaging metadata, build configuration and README content.
- Checked decoded files for sensitive assignments, long numeric identifiers, private key headers, absolute user paths, email addresses and high-entropy strings. The flagged release strings were GitHub links.
- Reviewed credential handling, logging and network destinations. The client reads environment variables or a local credentials file with restricted permissions. The REST transport uses HTTPS GET. The renewal command can update the local token.
- All 29 tests passed with python -m unittest tests.test_authentication tests.test_logging tests.test_requests tests.test_stream_tokens tests.test_exceptions.
- Scope excludes Git history, legacy distributions, the sibling MCP server, dependency vulnerability analysis and private account agreements. Repeat the archive checks on the actual upload files if rebuilt.

## Publication decision

[ICICI Direct's FAQ](https://www.icicidirect.com/faqs/fno/how-can-i-use-a-third-party-platform-to-trade-via-breeze-api) restricts third-party integrations for trading. It does not resolve whether distributing this read-only client is permitted. Confirm that scope with ICICI Direct before public release. The package license remains undecided.
