fn main() {
    // 只替换图标时也要重新编译 Windows 资源，避免主程序沿用旧图标。
    println!("cargo:rerun-if-changed=icons/icon.ico");
    tauri_build::build()
}
