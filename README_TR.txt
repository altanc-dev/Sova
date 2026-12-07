SOVA SUITE KURULUM (sırayla)

1) Zip içindeki .py dosyalarını (pi\ klasörü hariç) B:\sova\ içine kopyala. sova_patch.py eskisinin üstüne yazılır (yeni: testten geçmeyen yama geri alınır).
2) Yeni dosyalar yerindeyken 12_hub_hook.json'u B:\sova\patches\ içine koy ve Sova'ya "apply the patch" de. (Dosyalar yoksa önce kopyala, yoksa yeniden başlatma geri alınır.)
3) Pi için: pi\sova_pi_watchdog.py dosyasını scp ile Pi'ye at:
   scp pi\sova_pi_watchdog.py altoku@192.168.1.15:/home/altoku/
   Sonra Pi'deki sowa_pi.py'de "import pyaudio" satırının hemen altına "import sova_pi_watchdog" ekle (ya da bana yama yaptır). Mikrofon 2 dk veri vermezse Pi servisi kendini yeniden başlatır.
4) .gitignore'a ekle: data/  memory/  patches/  backups/  sova_learned.txt  ve token dosyaları.
5) Ekran anlama için bir kere: ollama pull moondream
6) Takvim (isteğe bağlı): Google Cloud'dan OAuth credentials.json indir -> C:\sova_private\credentials.json, sonra bir kere: python sova_calendar.py (tarayıcıda izin ver). Bağlı değilse takvim komutları yerel hatırlatıcı olarak kaydeder.

KOMUTLAR (İngilizce, şimdiki gibi)
- "add milk to my shopping list", "what's on my list", "take a note ...", "read my notes"
- "remind me tomorrow at 5 to study", "list reminders" (akşam 20:00'de yarının özetini kendisi söyler)
- "what's the latest news about X", "how much does X cost", "who won ..."
- "what's on my screen"
- "show the desktop", "switch window", "snap the window left", "scroll down", "press enter", "take a screenshot", "close this window" (confirm), "type ..." (confirm)
- "create a routine called study mode: open discord, set a timer for 25 minutes", "run study mode"
- "propose a change to ...: ..." -> test edilir -> "apply the proposal" / "discard the proposal"
- "run the self test"
Riskli işler hep "Say confirm, or cancel" ister.
