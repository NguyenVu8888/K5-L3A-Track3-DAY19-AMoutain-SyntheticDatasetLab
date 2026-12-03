# Team

LAB 19 · Dataset từ environment của bạn. Nhóm 1–3 người · 105 phút trong buổi · nộp 12:45–13:00.

Hai phần: **environment** (task + verifier) và **dataset** (sinh → chấm → lọc). Nộp ba thứ: code, dataset, README một trang. Cách chấm: [RUBRIC.md](RUBRIC.md).

## Thông tin nhóm

- Tên nhóm: `AMoutain`
- Lớp: `L3A`
- Nơi nộp: `https://github.com/NguyenVu8888/K5-L3A-Track3-DAY19-AMoutain-SyntheticDatasetLab`
- Task nhóm chọn: Synthetic Text-to-SQL trên SQLite tổng hợp (8 dạng câu hỏi SQL phân tích nghiệp vụ khó, xác định theo `seed`, kèm `primary_db` và `shadow_db` để chống hardcode đáp án).

## Thành viên

| STT | Họ và tên | MSSV | Vai |
| --: | --------- | ---- | --- |
|   1 | Nguyễn Quang Vũ | 2A202603407 | Environment, Verifier, Red-team, Dataset & README |
|   2 |           |      |     |
|   3 |           |      |     |

## Cá nhân

## Nguyễn Quang Vũ | 2A202603407

### Phần việc phụ trách

Phụ trách cả Phần 1 (Environment + Verifier + Red-team) và Phần 2 (Sinh, chấm lại, lọc dataset, manual audit và viết README):
- Environment: `src/env.py`
- Verifier `v1` / `v2` & Red-team: `src/verifier.py`, `src/redteam.py`
- Sinh dữ liệu & lọc thống kê: `src/generate.py`, `src/filter_stats.py`
- Dataset & báo cáo: `data/*`, `README.md`, `TEAM.md`

### Đóng góp cụ thể

- **Environment (`src/env.py`):** Xây dựng schema thương mại điện tử 4 bảng (`customers`, `products`, `orders`, `order_items`), `reset(seed)` sinh xác định 8 dạng bài toán SQL phân tích nghiệp vụ khó kèm `run_reference(task)` và `build_db(seed, shadow=True/False)`. Kiểm tra 50 seed (`0..49`): 50/50 lời giải chuẩn chạy đúng, 0/50 kết quả rỗng, 0/50 trùng giữa `primary_db` và `shadow_db`.
- **Verifier & Red-team (`src/verifier.py`, `src/redteam.py`):**
  - Thử lừa Verifier `v1` (ngây thơ) bằng 8 ca biên: `v1` bị lọt **3/8 ca** gồm: (1) hardcode kết quả `SELECT ... UNION ALL` khớp `primary_db`, (2) spam nhiều block ```` ```sql``` ```` (1 sai + 1 đúng), và (3) DML side-effect (`DELETE FROM orders ...; SELECT ...`).
  - Vá thành Verifier `v2`: yêu cầu đúng 1 block SQL và 1 câu lệnh `SELECT`/`WITH`, chạy sandbox read-only bằng `sqlite3.set_authorizer` + ngắt truy vấn lặp vô hạn bằng `set_progress_handler` (`500,000` VM steps), kiểm khớp cột/thứ tự/giá trị trên cả `primary_db` và `shadow_db`. Kết quả sau vá: `v2` sai **0/8 ca red-team** và đạt **50/50** trên lời giải tham chiếu.
- **Dataset & Audit (`src/generate.py`, `src/filter_stats.py`, `data/`):**
  - Qua 3 vòng pilot hiệu chỉnh độ khó (Pilot 1: 31/32 = 96.9% quá dễ → nâng độ khó Task Suite v2; Pilot 2: phát hiện thiếu chú thích đơn vị `discount_pct` 0..100 trong schema → vá schema; Pilot 3: 25/32 = 78.1%).
  - Chạy chính thức với `gemini-3.5-flash-lite` (`temperature=0.8`, 24 task `seed 0..23` × 4 lượt = **96 lượt**): **68/96 PASS (70.8%)**, giữ **64 mẫu PASS duy nhất** sau dedupe (`data/dataset_kept.jsonl`, loại 4 trùng), lưu **28 mẫu bị loại kèm lý do** (`data/dataset_rejected.jsonl`), ghép **6 cặp DPO** từ 3 task mixed (`data/dpo_pairs.jsonl`).
  - Chấm tay 20 mẫu ngẫu nhiên (`data/audit_sample.jsonl`, 10 PASS + 10 FAIL, `seed=42`): đồng ý **15/20** (10/10 PASS đúng; 5/10 FAIL đúng lỗi model; 5/10 FAIL là False Negative biên do làm tròn trung gian ở `monthly_mom_calendar_growth`, đã ghi rõ giới hạn trong `README.md`).
- **AI coding assistant:** Có sử dụng AI coding assistant để thiết kế cấu trúc code, viết script kiểm thử và rà soát số liệu; toàn bộ verifier, ca red-team và audit mẫu đều đã được tự chạy kiểm chứng trực tiếp.

### Bằng chứng

- Mã nguồn: [`src/env.py`](src/env.py), [`src/verifier.py`](src/verifier.py), [`src/redteam.py`](src/redteam.py), [`src/generate.py`](src/generate.py), [`src/filter_stats.py`](src/filter_stats.py).
- Dataset & thống kê: [`data/raw_rollouts.jsonl`](data/raw_rollouts.jsonl), [`data/dataset_kept.jsonl`](data/dataset_kept.jsonl), [`data/dataset_rejected.jsonl`](data/dataset_rejected.jsonl), [`data/dpo_pairs.jsonl`](data/dpo_pairs.jsonl), [`data/audit_sample.jsonl`](data/audit_sample.jsonl), [`data/stats.json`](data/stats.json).
- Lệnh chạy lại offline (không cần API key) để kiểm chứng verifier, red-team và tính lại toàn bộ số sinh / giữ / loại:
  ```powershell
  python -m src.env
  python -m src.redteam
  python -m src.filter_stats --input data/raw_rollouts.jsonl --out-dir data
  ```
- Phần chưa thực hiện: Chưa chạy fine-tune model trên tập `dataset_kept.jsonl` / `dpo_pairs.jsonl` (lab không bắt buộc) và chưa sửa prompt làm tròn trung gian cho template `monthly_mom_calendar_growth` để giữ nguyên tính nhất quán với pool đã sinh (đã ghi rõ trong mục Giới hạn của `README.md`).