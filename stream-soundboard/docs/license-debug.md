# ライセンスのデバッグ（開発者専用）

Windows でリポジトリの stream-soundboard ディレクトリから起動:

    py -3 debug_main.py --debug --license=pro
    py -3 debug_main.py --debug --license=free
    py -3 debug_main.py --debug --license=cancelled --network=offline

起動後、ヘルプ → バージョン情報 → バージョンボタンを7回クリック → Ctrl+Shift+F12。
コンソールの適用で即時変更、リセットで actual（未接続のため FREE）へ戻る。
再起動すると指定引数の状態に戻る。仮想日時、期限、最終認証日時は ISO 8601（省略時 UTC）。
--debug-reset は他のシミュレーション引数を無視して初期値で起動する。

## 制限
現行の40枠はユーザー登録音源。各プロファイルでBGM/SEそれぞれ3件または20件を
シミュレートする。降格時は各種別で並び順の先頭N件を利用可能とし、
それ以外の音源・設定は保持する。並べ替えで利用対象を選択できる。
既に開始した再生は停止しない。再生要求と非同期読込完了時に判定する。
登録・種別変更・複数ファイルドロップに制限を適用する。
プロファイルの読込・履歴復元は既存データを保持するため許可し、再生時に制限する。

通信異常 offline/timeout/500 は有効期限内かつ最終認証から72時間未満でのみ
PRO を維持する。401/403/invalid は FREE。payment-failed は猶予期間終了状態。
仮想日時は固定値であり、時間経過はコンソールで変更する。実際の通信や決済は発生しない。

## 安全性と未対応
開発用設定は ~/.stream_soundboard-debug/config.json に隔離。
通常の main.py と製品用 PyInstaller spec は開発用入口を使用しない。
開発用ローカル起動自体を許可条件とし、製品版に隠しパスワードや認証迂回を置かない。
Google/Stripe連携・本番ライセンス・標準搭載音源の配信は別工程。
標準音源の3/20制限も未接続。ネットワークは疑似判定であり実際のHTTPスタブではない。
開発者向け詳細ログの切替は未実装。

## テスト
    py -3 -m pytest tests/test_debug_license.py -q

通常の Windows validation workflow でも回帰テストを実施する。
