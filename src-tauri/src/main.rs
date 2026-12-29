// Windows 릴리즈 빌드에서 검은 콘솔 창이 함께 뜨지 않도록 설정 (셀러킷과 같음)
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    unicut_lib::run()
}
