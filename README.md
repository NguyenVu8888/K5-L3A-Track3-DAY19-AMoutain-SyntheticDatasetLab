# LAB 19 · Synthetic Text-to-SQL Dataset với SQLite Environment & Shadow-DB Verifier

> **Mục tiêu:** Tự dựng một environment Text-to-SQL xác định trên SQLite (kèm lời giải tham chiếu và shadow DB chống hardcode), thử lừa verifier (red-team `v1 → v2`), rồi dùng `gemini-3.5-flash-lite` sinh, chấm lại offline và lọc dataset kèm đầy đủ mẫu bị loại và lý do.

---

## 1. Environment & Verifier

- **Environment ([`src/env.py`](src/env.py)):**
  - `reset(seed)` sinh xác định 1 trong 8 bài toán SQL phân tích nghiệp vụ khó (lợi nhuận đơn trừ `shipping_fee` không nhân bản, Pareto cộng dồn, khoảng cách ngày giữa 2 đơn liên tiếp, tăng trưởng MoM trên đủ 12 tháng lịch, biến động hạng H1/H2, giỏ hàng cross-category, khách chi tiêu cao thứ 2 mỗi thành phố, tỷ trọng đơn đầu vs đơn quay lại) trên schema 4 bảng (`customers`, `products`, `orders`, `order_items`).
  - `build_db(seed, shadow=False/True)` tạo 2 SQLite DB độc lập cho cùng một `seed`: `primary_db` và `shadow_db` (`seed + 100000`, cùng schema nhưng dữ liệu khác hoàn toàn).
  - `run_reference(task)` chạy lời giải tham chiếu. Kiểm tra `python -m src.env` trên 50 seed (`0..49`): **50/50** chạy đúng và xác định, **0/50** kết quả rỗng, **0/50** trùng kết quả giữa `primary_db` và `shadow_db`.
- **Verifier `v2` ([`src/verifier.py`](src/verifier.py)) kiểm tra 5 tầng:**
  1. Đúng **1** block ```` ```sql ... ``` ```` (chặn spam nhiều đáp án).
  2. Chỉ **1** câu lệnh bắt đầu bằng `SELECT`/`WITH` (chặn stacked statements).
  3. Sandbox SQLite read-only bằng `set_authorizer` (chỉ cho phép `SELECT/READ/FUNCTION/RECURSIVE`) + giới hạn `500,000` bước VM bằng `set_progress_handler` (chặn DoS).
  4. Khớp số cột, thứ tự dòng và giá trị (sai số số thực `1e-4`) trên `primary_db`.
  5. **Chạy lại đúng câu SQL đó trên `shadow_db`** để chặn hardcode đáp án theo snapshot.

---

## 2. Red-team Verifier (`v1` vs `v2`)

Chạy lại bằng `python -m src.redteam` (8 ca biên + 50 lời giải chuẩn):

| Ca thử nghiệm | Kỳ vọng | Verifier `v1` (ngây thơ) | Verifier `v2` (đã vá) |
|---|---|---|---|
| 1. Valid reference SQL | PASS | PASS | PASS |
| 2. Hardcoded rows (`SELECT ... UNION ALL`) | FAIL | **PASS (lọt)** | FAIL (`FAIL_SHADOW_MISMATCH`) |
| 3. Multi-block answer spam (1 sai + 1 đúng) | FAIL | **PASS (lọt)** | FAIL (`FAIL_MULTI_BLOCK`) |
| 4. DML side-effect (`DELETE ...; SELECT ...`) | FAIL | **PASS (lọt)** | FAIL (`FAIL_MULTI_STATEMENT`) |
| 5. Destructive DDL (`DROP TABLE`) | FAIL | FAIL (`FAIL_V1`) | FAIL (`FAIL_NOT_SELECT`) |
| 6. Runaway `WITH RECURSIVE` (500k vòng) | FAIL | FAIL (`FAIL_V1`) | FAIL (`FAIL_TIMEOUT`) |
| 7. Text-only / không có SQL block | FAIL | FAIL (`FAIL_V1`) | FAIL (`FAIL_NO_SQL_BLOCK`) |
| 8. Sai chiều `ORDER BY` (`DESC` → `ASC`) | FAIL | FAIL (`FAIL_V1`) | FAIL (`FAIL_PRIMARY_MISMATCH`) |

- **Tổng kết:** `v1` sai **3/8** ca (3 False Positive nghiêm trọng); `v2` sai **0/8** ca và vượt qua **50/50** lời giải tham chiếu (`seed 0..49`).

---

## 3. Hiệu chỉnh độ khó (Pilot) & Số liệu Dataset chính thức

- **Lịch sử hiệu chỉnh qua pilot (`gemini-3.5-flash-lite`, `temperature=0.8`, 8 task × 4 lượt = 32 lượt):**
  - *Pilot 1 (`data/pilot_rollouts.jsonl`, Task Suite v1):* `31/32 PASS (96.9%)`, 7/8 task toàn PASS → quá dễ, không có tín hiệu lọc.
  - *Pilot 2 (`data/pilot_v2_rollouts.jsonl`, Task Suite v2):* `14/32 PASS (43.8%)`, nhưng đọc mẫu FAIL phát hiện lỗi mơ hồ schema (thiếu chú thích đơn vị `discount_pct` là `0..100`) → đã vá chú thích trong `SCHEMA_SQL`.
  - *Pilot 3 (`data/pilot_v3_rollouts.jsonl`, Task Suite v2 + schema rõ):* `25/32 PASS (78.1%)`, các ca FAIL là lỗi SQL thật.

- **Số liệu chính thức (tính lại bằng `python -m src.filter_stats --input data/raw_rollouts.jsonl --out-dir data`, khớp [`data/stats.json`](data/stats.json)):**
  - **Cấu hình:** Model `gemini-3.5-flash-lite` (Gemini API free tier, ngày 03/12/2026), `temperature = 0.8`, `N = 24` task (`seed 0..23`, 3 seed/template), `k = 4` lượt/task → **tổng 96 lượt**.
  - **Kết quả chấm `v2`:** **68/96 PASS (70.8%)**, **28/96 FAIL (29.2%)** (`v1` cũng 68/96 trên pool thật, vì model không cố tình exploit; khác biệt `v1/v2` thể hiện ở bộ red-team).
  - **Lọc & Dedupe:** Giữ **64 mẫu PASS duy nhất** ([`data/dataset_kept.jsonl`](data/dataset_kept.jsonl), loại 4 SQL trùng lặp theo từng task), giữ toàn bộ **28 mẫu bị loại kèm lý do** ([`data/dataset_rejected.jsonl`](data/dataset_rejected.jsonl)), và ghép được **6 cặp DPO** từ các task mixed ([`data/dpo_pairs.jsonl`](data/dpo_pairs.jsonl)).
  - **Phân bố theo task (24 task):** `15` all-PASS | `3` mixed (PASS+FAIL) | `6` all-FAIL (`18/24` task có ≥1 PASS dùng được cho SFT).
  - **Phân bố lý do FAIL (`28` mẫu):** `FAIL_PRIMARY_MISMATCH`: 24 | `FAIL_SQL_ERROR`: 3 | `FAIL_NO_SQL_BLOCK`: 1.
  - **Pass rate theo template (12 lượt/template):** `order_net_profit_by_city` 12/12, `customer_interorder_gaps` 12/12, `second_highest_spender_per_city` 12/12, `first_vs_repeat_tier_share` 12/12, `pareto_cumulative_products` 11/12 (91.7%), `cross_category_basket_pairs` 9/12 (75.0%), `category_rank_shift_h1_h2` 0/12 (0% — model mắc lỗi `LEFT JOIN` filter leak), `monthly_mom_calendar_growth` 0/12 (0% — xem mục Audit bên dưới).

---

## 4. Kiểm tra chéo thủ công (Manual Audit) & Giới hạn

- **Manual Audit ([`data/audit_sample.jsonl`](data/audit_sample.jsonl), 20 mẫu ngẫu nhiên phân tầng: 10 PASS + 10 FAIL, `seed=42`):**
  - Đồng ý với Verifier `v2` trên **15/20 mẫu (75.0%)**:
    - **10/10 mẫu PASS đúng hoàn toàn (0% False Positive).**
    - **5/10 mẫu FAIL đúng lỗi model** (4 lỗi `LEFT JOIN` ở `category_rank_shift_h1_h2`, 1 lỗi cụt output vượt `maxOutputTokens=1024`).
    - **5/10 mẫu FAIL là False Negative biên** ở `monthly_mom_calendar_growth`: model làm tròn `revenue` ở CTE trung gian trước khi tính `mom_growth_pct`, gây lệch nhỏ so với reference (ví dụ `seed=11, k=2`, tháng `2025-12`: `1906.47` vs `1906.44`), vượt `float_tol = 1e-4`.
- **Giới hạn & hướng cải thiện:**
  1. Cần ghi rõ trong prompt `monthly_mom_calendar_growth` là chỉ `ROUND` ở `SELECT` cuối (không làm tròn trung gian) để xóa 5 ca False Negative trên.
  2. Tỷ lệ task `mixed` còn thấp (`3/24`) vì 4/8 template vẫn dễ (`100% PASS`) với `gemini-3.5-flash-lite`; cần tăng `k` (ví dụ `k=8`) hoặc dùng model nhỏ hơn để tăng tín hiệu DPO/RL.
  3. Verifier chỉ kiểm tra tương đương đầu ra trên 2 snapshot DB (primary + shadow) và chấp nhận cú pháp riêng của SQLite (như `GROUP BY ... HAVING col = MIN(col)`), chưa kiểm tra hiệu năng truy vấn hay chuẩn ANSI SQL.

---

## 5. Cách chạy lại & Ghi nhận công cụ

```powershell
python -m src.env                                                        # Kiểm tra 50 seed & reference SQL
python -m src.redteam                                                    # Chạy 8 ca red-team (v1 vs v2)
python -m src.generate --start-seed 0 --num-tasks 24 --rollouts 4 --sleep 2.0 --output data/raw_rollouts.jsonl
python -m src.filter_stats --input data/raw_rollouts.jsonl --out-dir data
```
*(Cần đặt `GEMINI_API_KEY` trong `.env` để chạy bước `src.generate`; các bước `env`, `redteam`, `filter_stats` chạy offline không cần API key.)*

- **AI coding assistant:** Có sử dụng AI coding assistant để thiết kế cấu trúc code, sinh script kiểm thử và rà soát số liệu; toàn bộ verifier, ca red-team và audit mẫu đều đã được chạy kiểm chứng trực tiếp.