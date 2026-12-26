import { productName, bundle } from '../src-tauri/tauri.conf.json'

// 直接使用打包信息，让客户端署名和安装包保持一致。
export const PRODUCT_NAME = productName
export const COMPANY_NAME = bundle.publisher
export { author as DEVELOPER_NAME } from '../package.json'
export { default as PRODUCT_ICON } from '../src-tauri/icons/128x128.png'
