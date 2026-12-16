# 9710 進料台與模型設定

2026-12-17 · #100 · 34 號 Ribbon

首頁按收件匣、解析中、待審核、處理中、已入庫切換。按已入庫後可用空格分開多個關鍵字搜尋檔名。需確認段落的文件只能進確認清單或跳過。切章、手動放行、失敗重試、收斂狀態、服務連結和 MinerU 金鑰入口保留。背景由本機畫布繪製，字型隨程式提供。開頁、搜尋和輪詢都不呼叫生成模型。

## 候選清單

在現有部署的 `.env` 正本設定以下選用鍵，每欄都是英文逗號分開的模型 ID，必須包含現用 ID。空白、格式錯誤或不含現值的清單只顯示現值。新增候選前應核實端點、模型參數和帳號權限。選項不包含向量模型。

| 工作 | 現用型號 | 選單 |
| --- | --- | --- |
| 讀論文 | `LLM_MODEL` | `INTAKE_LLM_MODEL_OPTIONS` |
| 表格辨識 | `PP_EYE_A_MODEL` | `INTAKE_PP_EYE_A_MODEL_OPTIONS` |
| 交叉比對 | `PP_EYE_B_MODEL` | `INTAKE_PP_EYE_B_MODEL_OPTIONS` |
| 第三票 | `PP_EYE_C_MODEL` | `INTAKE_PP_EYE_C_MODEL_OPTIONS` |

9710 沿用管理端的同源檢查，沒有獨立登入。開放選單前先確認只有可信任的管理者能連入。瀏覽器只能選型號，不能提交端點或憑證。

### 12th 和 Luna

- 讀論文預設保留 `deepseek-v4-flash`。設定 `INTAKE_LLM_MODEL_OPTIONS=deepseek-v4-flash,qwen4-35b-a3b-ud-iq4_xs` 可選本機 Qwen4。切換時程式一併切換服務網址及關閉思考的參數。12th 必須保持連線。這項變更會影響 LightRAG 共用的文字模型，包含查詢。
- 本機端點固定為 `https://florian-12th.pleco-acoustic.ts.net/v1`。切到本機時，文字端憑證欄使用 `none`，原本共用的 DeepSeek 金鑰改放在表格辨識欄。切回時恢復共用。若已有獨立的表格金鑰或參數不符合預期，切換會中止。
- 表格辨識維持 `deepseek-flash`，第三票維持 12th 的 Qwen4。兩者與交叉比對須分屬不同家族。讀論文不算一票。
- 新範本選用 `PP_EYE_B_MODEL=gpt-6-luna`，`INTAKE_PP_EYE_B_MODEL_OPTIONS=gpt-5.6-luna,gpt-6-luna` 保留舊版可選。既有部署須另外套用設定。兩組實測分開記在 `tests/model-observations.json`，A-23 和選單都依 A、B 的確切型號配對查核。
- 2026-12-17 的三張合成表來自 `tests/fixtures/ribbon_tables.py`。以 `postprocess.py check` 逐張裁圖，DeepSeek Flash 與 GPT-6 Luna 各自對照表格文字均為 52/52。既有比對器只計入 50 格，未計入 I 和 II，需另核對原始文字。測試未涵蓋真實論文及跨頁表格。

## 套用與復原

1. 等佇列、工作執行緒和索引都閒置，避免同時從 CLI 進料、部署或編輯設定。選「測試並套用」再確認。只測有變更的欄位。以短文字或單色 PNG 做連線與回覆測試，可能收費，不傳文件。這項測試不能證明論文抽取品質。
2. 測試全部通過後再次檢查是否閒置、設定檔有無被修改。保留原有符號連結，只更新它指向的檔案。看圖模型供後續工作使用。切換讀論文模型會用 Docker Compose 重建 lightrag 服務，短暫中斷，等待健康檢查並核對實際型號。
3. 重建或型號核對失敗時，嘗試恢復原檔並用原型號重建。若復原也失敗，停止進料，由管理者核對設定、容器狀態與健康回覆。成功後依既有程序重封加密備份。介面本身要退版可用既有部署流程還原前一個版本，這不會自動還原模型設定。

## 驗收

- 本機用 `uv run --frozen pytest -q tests/test_intake_ribbon.py`，模型與 Docker 都用模擬回覆。桌機與手機的離線頁面在 12th 的 `D:\_scratch\lightrag\261217_ribbon\idle.html`。
- 經核准後在獨立 Linux 工作目錄用測試資料執行 `uv run --frozen pytest -q tests/test_intake*.py tests/test_mineru_token.py tests/test_eye_swap.py tests/test_compat_check_helpers.py`。不要連正式資料目錄或複製正式金鑰。
- 另經核准後驗證真實模型及服務重建。用原型號核對回復狀態。不要以本機模擬通過代替上線驗收。
