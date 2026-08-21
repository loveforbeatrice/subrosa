import sys
import warnings

# macOS'un sistem Python'u LibreSSL ile derlendiği için urllib3 her çağrıda
# zararsız bir uyarı basıyor. Komut satırında bu, çıktının okunmasını zorlaştırdığı
# için yalnızca bu uyarı susturulur.
warnings.filterwarnings("ignore", message=r".*OpenSSL.*")

from masking.cli import main  # noqa: E402  (uyarı filtresi importtan önce kurulmalı)

sys.exit(main())
