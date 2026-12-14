import {defineConfig} from '@playwright/test'

export default defineConfig({
  testDir:'./tests',
  use:{baseURL:process.env.E2E_URL || 'http://localhost:8080',
       launchOptions:{executablePath:process.env.CHROMIUM_PATH}},
  projects:[{name:'desktop',use:{viewport:{width:1366,height:850}}},
            {name:'mobile',use:{viewport:{width:390,height:844}}}],
})
