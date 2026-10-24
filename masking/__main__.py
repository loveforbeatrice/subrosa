import sys
import warnings

# macOS'un sistem Python'u LibreSSL ile derlendiği için urllib3 her çağrıda
# zararsız bir uyarı basıyor. Komut satırında bu, çıktının okunmasını zorlaştırdığı
# için yalnızca bu uyarı susturulur.
warnings.filterwarnings("ignore", message=r".*OpenSSL.*")

from masking.cli import main  # noqa: E402  (uyarı filtresi importtan önce kurulmalı)

# Paralel analiz süreçleri (spawn) ana modülü yeniden içe aktarabilir; komut
# yalnızca doğrudan çalıştırıldığında yürüsün.
if __name__ == "__main__":
    sys.exit(main())
