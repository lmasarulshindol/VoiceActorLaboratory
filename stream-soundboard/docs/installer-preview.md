# NSIS インストーラー試作版

対象: 現行 StreamSoundboard 2.0.0 (Windows x64)。アプリのバージョンは変更しない。
本体のインストール、登録、更新（上書き）、アンインストールと任意の VB-CABLE 導入支援を試作する。
初回ウィザード、デバイス自動設定、音声の実機試験は次工程。正式リリースではない。

## ビルド
Windows に Python 3.12、NSIS 3.x を導入し、stream-soundboard で以下を実行する。
```powershell
py -3 -m pip install -r requirements.txt
.\build_installer.ps1
```
dist/installer に EXE と SHA256 ファイルが生成される。
通常版は VB-CABLE 未導入時に公式ページを開く。オフライン同梱版は公式の標準 ZIP を取得し、独立に確認した SHA256 を指定する。
```powershell
.\build_installer.ps1 -VbCableZip C:\Downloads\VBCABLE_Driver_Pack46.zip -VbCableSha256 <verified-sha256>
```
ZIP の一致とセットアップ実行ファイルの Authenticode 署名を検証する。想定外の署名や構造は拒否する。公式ファイルはリポジトリには追加しない。
https://vb-audio.com/Cable/ / https://vb-audio.com/Services/licensing.htm
VB-CABLE は VB-Audio の Donationware。寄付歓迎。業務配布条件を確認すること。

## 安全性
- 本体は固定の Program Files 配下。通常の起動はスタートメニューから（管理者で起動しない）。
- インストール版の設定は `%LOCALAPPDATA%\StreamSoundboard\config.json` にユーザー別に保存します。旧版のインストール先から設定をコピーしても原本は残します。
- VB-CABLE の検出が不明な場合は導入しない。既存ドライバーを更新・削除しない。
- ドライバーは公式 UI で明示操作。サイレント引数は未検証のため使用しない。
- /S ではドライバー処理、外部サイト表示、再起動をしない。
- アンインストール時もユーザー設定・VB-CABLE・OS 既定機器は保持。
- 署名なしの試作 EXE は SmartScreen 警告が出ることがある。警告を回避するため保護機能を無効にしない。
- 上書き更新は試作版の同一バージョンを対象とする。旧版の残存ライブラリ除去・ロールバックは正式版までに設計する。

## 検証
CI: 既存 pytest、NSIS コンパイル、/S 本体導入、起動、同一版再導入、アンインストール、設定領域の保持を検証する。
有人実機: VB-CABLE 未導入/導入済み/無効、UAC 拒否、公式セットアップ中断、再起動、Discord 送出、ヘッドホン、アンインストール後の既存 VB-CABLE、Windows 11 x64。
CI の成功は実機音声の成功ではない。各状態の結果を記録する。
