# p2l —— psd2live 运行时（Godot 节点 P2LCharacter）

psd2live 驱动（`src/avatar/drivers/p2l/`）用它播 `.p2lrt` 绑定。来源是 PSD2Live 仓库的 `runtime/godot`
（godot-rust GDExtension，MIT，见 `LICENSE`）。这里没放编译好的 DLL，占位形象（帧动画）也用不到它。
想用绑定驱动，自己编译，再把 `p2l.gdextension.example` 改名成 `p2l.gdextension`。

- 版本：PSD2Live 3.6.7，源码提交 `bfadd8343774d5b6208146060c4fa175d84a0f4f`
- 编译（godot-rust 0.5.5 要 rustc ≥ 1.94）：

  ```bash
  cd <PSD2Live 源码>/runtime/godot
  cargo +1.94.0 build --release
  ```

  产物 `target/release/p2l_godot.dll` 拷到 `bin/`。
- 节点用法见源码 `runtime/godot/README.md`。
- 新克隆的仓库要先导入一次（打开编辑器，或 `godot --headless --import`），Godot 才会登记这个扩展。
