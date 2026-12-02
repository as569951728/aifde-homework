import {defineConfig} from 'vite';
export default defineConfig({build:{rollupOptions:{onwarn(warning, warn){if(warning.code==='MODULE_LEVEL_DIRECTIVE'&&warning.message.includes('use client'))return;warn(warning);},output:{manualChunks:{'antd':['antd','@ant-design/icons'],'pro':['@ant-design/pro-components'],'react':['react','react-dom']}}}},server:{proxy:{'/api':'http://127.0.0.1:8780'}}});
