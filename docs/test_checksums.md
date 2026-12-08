# Locked Test Checksums (SHA-256)

Mọi file test dưới đây đã được khóa theo quy trình `strict-subtask-testing`. Tuyệt đối không chỉnh sửa sau khi khóa nếu chưa có phê duyệt rõ ràng từ người dùng (D11).

| Phase | Test File | SHA-256 | Ghi chú / Trạng thái |
| :--- | :--- | :--- | :--- |
| v1.4 (Baseline) | `tests/test_notion_upsert_and_eod.py` | `5a2196008a8a1f230d28baffeb963c89111fde17256143547675642776a854d9` | Khóa gốc v1.4 (giữ nguyên) |
| v1.4 (Baseline) | `tests/test_eod_sliding_window.py` | `076bbe1b63a726cdfc2555dedd64281edb2b96f3cb4232fa3451fb1239920b47` | Khóa gốc v1.4 (giữ nguyên) |
| Phase 0 (bản khóa đầu) | `tests/test_phase0_foundation.py` | `c515630526977f04f7153099290aa5b345b27be8d0d032c9dd425f5886a47874` | Lưu lịch sử — lỗi `git reset HEAD` trên repo tạm chưa có commit (dòng 473) & chuỗi `ntn_` liền mạch (dòng 467) |
| Phase 0 (đã duyệt D11) | `tests/test_phase0_foundation.py` | `2a06032561816fd1bfa3b2d76c83580c77ea4ad3a9823eab8a52b59e75736233` | Hiệu lực hiện hành — người dùng duyệt lúc `2026-12-08 13:35:44 +07:00` để sửa đúng dòng 467 & 473, giữ nguyên 100% assertion |
| Phase 1 | `tests/test_phase1_discord_bot.py` | `d02c8a3a6cd129986768eb568873493a6e3190780fbf8262769301a236a4d383` | Khóa gốc Phase 1 |
| Phase 2 | `tests/test_phase2_subtask_modal.py` | `25e6ff7f597ab048c8def82a0ef6286f16fac632ab5ef5534a7da3f95e9e4d08` | Khóa gốc Phase 2 |
| Phase 3 | `tests/test_phase3_makeup_engine.py` | `23c9bcedf4936c5d2ea473368dcce4c6251c1261e4d342b5027e24d3e2cf2037` | Khóa gốc Phase 3 |
| Phase 4 | `tests/test_phase4_interactive_eod.py` | `7a8da95cc9e0c8b6c17170a9c37a38e223a076eb0d9d85c1085c3c18e2c7fbbc` | Khóa gốc Phase 4 |
| Phase 5 | `tests/test_phase5_llm_assistant.py` | `bafa0abc849222d58e093ea79e46563a07807f3fb4b0d50dbd8d828ac5084530` | Khóa gốc Phase 5 (22 câu mẫu tiếng Việt) |
