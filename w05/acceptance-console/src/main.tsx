import React from 'react';
import ReactDOM from 'react-dom/client';
import { ConfigProvider, App as AntApp } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import App from './App';
import 'antd/dist/reset.css';
import './style.css';
ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><ConfigProvider locale={zhCN} theme={{token:{colorPrimary:'#176b68',borderRadius:8,fontFamily:'-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif',colorBgLayout:'#f4f6f8'},components:{Menu:{itemSelectedBg:'#e6f3f0',itemSelectedColor:'#176b68'},Table:{headerBg:'#f5f7f9'}}}}><AntApp><App/></AntApp></ConfigProvider></React.StrictMode>);
