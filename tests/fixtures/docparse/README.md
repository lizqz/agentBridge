# Document parser fixtures

These files are byte-for-byte snapshots of heterogeneous interface documents
already tracked in this repository. They keep parser regression tests independent
from the layout of the top-level sample-document directory.

| Fixture | Source | SHA-256 |
| --- | --- | --- |
| `yiwu-quick-loan-bank-interface-2026.docx` | `接口文档/义乌快贷银行接入(2026).docx` | `c8e3f0243375639def2f70e7c816a150be13d9ff497bb351c7189c4c73cb8f7b` |
| `bank-direct-interface-20250624.docx` | `接口文档/公积金中心和银行直连接口20250624(定稿).docx` | `f5d663230688d8b260d5a4a34173508ac0d550a4944249172c2bb8b029fa84b1` |

The tests intentionally assert only that fields and transactions are both
recognized. Exact counts may increase as the generic parser improves.
