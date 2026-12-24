# eCourse 前端

前端使用 Vue 3、Nuxt UI 4 與 Vite。FastAPI 會先輸出本地化 HTML。瀏覽器依序載入佈景、Nuxt UI 和原本的頁面互動程式。保留表單欄位名稱、元素 ID 和 `data-*` 屬性，讓拖曳、篩選與成績試算繼續使用同一份資料。

Docker 建置會自動執行前端編譯。本機開發請使用 Node.js 22，在此目錄執行以下指令。

```sh
npm ci
npm run build
```

產物位於 `../src/ecourse/web/static/ui/`。修改 Vue 元件或主題後請重新編譯。若變更 Nuxt UI 版本或色票，請核對瀏覽器產生的 `#nuxt-ui-colors` 樣式與 FastAPI 的 CSP 雜湊，並檢查深淺色模式。圖示隨前端一起打包。
