# SafeVision: Sistema de Monitoreo de EPP para Laboratorios

## Descripción
SafeVision es un prototipo académico de apoyo al personal de laboratorio. Durante una práctica activa verifica, mediante visión artificial, la **presencia visible** del Equipo de Protección Personal (EPP) exigido en laboratorios de Química y Física y envía alertas al encargado, que confirma o descarta cada una. No graba video y no reemplaza la supervisión humana.

## Guía de instalación paso a paso (en otra PC)

Esta guía lleva SafeVision a una PC nueva con Windows 10 u 11, desde cero, hasta tenerlo funcionando. Se probó
clonando los repositorios desde GitHub en una carpeta vacía, con Python 3.14 y Node.js 24, sin GPU.

SafeVision tiene **dos partes** y las dos tienen que estar en marcha a la vez:

| Parte | Carpeta | Qué hace | Puerto |
|---|---|---|---|
| Backend | `safevison_baken` (este repositorio) | Analiza el video con YOLO, aplica las reglas y guarda todo en la base | 8000 |
| Frontend | `safevision-web` | La página web que se abre en el navegador | 5173 |

### Paso 0. Qué necesitas
- PC con **Windows 10 u 11** de 64 bits, 8 GB de RAM o más y unos **5 GB libres** en el disco.
- **Internet** durante la instalación: se descargan unas librerías de ~1 GB (PyTorch y otras).
  Después funciona sin internet en la red local.
- Una cámara (webcam del PC, cámara IP o un celular) o un video `.mp4` para probar. Es opcional.
- Unos **30 minutos** la primera vez, sobre todo por las descargas.

### Paso 1. Instalar los programas necesarios (una vez por PC)
Instala estos tres programas. Si ya los tienes, comprueba que la versión sea suficiente (paso 1.4).

1. **Python 3.12 o superior** (se recomienda 3.13 o 3.14): https://www.python.org/downloads/
   - En la primera pantalla del instalador marca **"Add python.exe to PATH"** y después *Install Now*.
   - Python 3.11 o anterior **no sirve**: algunas librerías (por ejemplo `numpy`) exigen 3.12 o superior.
2. **Node.js, versión LTS** (22 o 24): https://nodejs.org. Acepta las opciones por defecto.
   Vite exige como mínimo Node.js 20.19 o 22.12.
3. **Git**: https://git-scm.com/download/win. Acepta las opciones por defecto.
4. **Comprueba** que quedaron instalados. Abre una ventana **nueva** de PowerShell (menú Inicio, escribe
   *PowerShell*) y ejecuta:
   ```powershell
   python --version     # debe decir Python 3.12.x o superior
   node --version       # debe decir v22.x o v24.x
   npm --version
   git --version
   ```
   Si alguno dice *"no se reconoce como comando"*, cierra PowerShell y ábrelo de nuevo. Si sigue igual, reinstala
   ese programa. En el caso de Python, marca *Add to PATH*.
   Si `python` abre la Microsoft Store, desactiva el alias en *Configuración → Aplicaciones → Configuración
   avanzada de aplicaciones → Alias de ejecución de aplicaciones* (apaga *python.exe* y *python3.exe*).

### Paso 2. Descargar el proyecto
Los dos repositorios deben quedar **en la misma carpeta** y con estos **nombres exactos** de carpeta: la web en
modo HTTPS busca el certificado en `..\safevison_baken\certs`.

```text
C:\git\universidad\
├── safevison_baken\   (backend, este repositorio)
└── safevision-web\    (frontend)
```

En PowerShell:
```powershell
mkdir C:\git\universidad
cd C:\git\universidad
git clone https://github.com/alfredo124/safevision-baken.git safevison_baken
git clone https://github.com/alfredo124/safevision-web.git safevision-web
```
Fíjate en que el repositorio del backend se llama `safevision-baken` en GitHub, pero la carpeta debe ser
`safevison_baken`. El último argumento del `git clone` se encarga de eso.

*Sin Git:* en cada página de GitHub pulsa **Code → Download ZIP**, descomprime y renombra las carpetas
exactamente como arriba (quita el `-main` que añade GitHub).

### Paso 3. Instalar el backend (una vez)
1. Abre la carpeta `C:\git\universidad\safevison_baken` en el Explorador de archivos.
2. Haz doble clic en **`instalar.bat`**. Se abre una ventana negra que:
   - comprueba que Python sea 3.12 o superior;
   - crea un entorno virtual en `.venv` (las librerías quedan dentro del proyecto, no en todo el PC);
   - instala `requirements.txt`, lo que tarda **10-20 minutos** la primera vez (PyTorch pesa ~1 GB);
   - crea el usuario administrador **`admin`** y te pide su **contraseña** (mínimo 6 caracteres).
     **Al escribirla no se ve nada**: es normal. Escríbela y pulsa Enter. Anótala: la necesitarás para entrar.
3. Al terminar dice `Listo. Para arrancar el backend: iniciar.bat`. Pulsa una tecla para cerrar.

Si la ventana muestra `[ERROR]`, revisa *Solución de problemas*, al final de esta guía.
Si cerraste la ventana sin crear la contraseña, no pasa nada: la web lo pedirá al abrirla (paso 5).

### Paso 4. Instalar el frontend (una vez)
1. Abre la carpeta `C:\git\universidad\safevision-web`.
2. Haz doble clic en **`instalar.bat`**. Ejecuta `npm install` (1-3 minutos) y termina con `Listo`.

### Paso 5. Arrancar SafeVision (cada vez que lo uses)
Siempre en este orden, y **deja las dos ventanas abiertas** mientras uses el sistema:

1. Doble clic en **`safevison_baken\iniciar.bat`**. Espera a ver
   `Application startup complete` y `Uvicorn running on http://0.0.0.0:8000`.
   Si Windows pregunta por el **Firewall**, pulsa *Permitir acceso*.
2. Doble clic en **`safevision-web\iniciar.bat`**. Espera a ver `Local: http://localhost:5173/` y una línea
   `Network: http://192.168.x.x:5173/` (esa dirección sirve para otros equipos; paso 7).
3. Abre el navegador (Chrome, Edge o Firefox) en **http://localhost:5173**.
4. Entra con el usuario **`admin`** y la contraseña del paso 3.
   - Si no creaste la contraseña en el paso 3, la web abre *Configuración inicial* para crear el primer
     administrador.

**Comprobación rápida:** http://localhost:8000/health debe mostrar `{"status":"ok"}`.

**Para apagarlo:** en cada ventana pulsa `Ctrl + C` (y `S` si pregunta) o simplemente ciérrala.
Los datos quedan guardados en `safevison_baken\safevision.db`.

### Paso 6. Primer uso de la aplicación
1. **Agregar una cámara:** en *Monitoreo en vivo* elige una opción:
   - *Detectar cámaras del PC servidor*: la webcam o cámara USB del PC donde corre el backend;
   - *Agregar nueva cámara* (el botón **+**): subir un video `.mp4` (se guarda en `videos\cameras\`) o una URL RTSP/HTTP de una cámara IP;
   - *Usar la cámara de este dispositivo*: un celular o laptop como cámara (necesita HTTPS, paso 7b).
2. **Configurar las reglas:** en *Configurar reglas* elige el taller (por ejemplo *Laboratorio de Química*),
   asígnale la cámara con **Añadir Cámara** y marca el EPP obligatorio (guantes, lentes, bata...). Los cambios se
   guardan solos al marcarlos.
3. **Iniciar la práctica:** en el mismo taller pulsa **Iniciar práctica**.
   - La primera vez se descarga el modelo `yolo11n-pose.pt` (6 MB) y se mide la velocidad del PC: tarda unos
     segundos más.
   - El análisis sigue aunque cierres la página; solo se detiene con **Finalizar práctica**.
4. **Validar alertas:** cuando alguien no lleva el EPP aparece una alerta (abajo a la derecha en el PC, arriba en
   el celular). Revisa las evidencias y pulsa *Confirmar: corregido*, *Confirmar: retirado* o *Descartar*.
5. **Consultar y reportar:** *Historial de incidencias* (filtros por fecha y práctica), *Reportes SST* (emitir el
   documento y guardarlo en PDF), *Bitácora* (quién hizo qué) y *Usuarios y locales* (crear encargados por laboratorio).

Opcional, para usar los códigos del reglamento de Química: con el backend detenido, abre PowerShell en
`safevison_baken` y ejecuta:
```powershell
.venv\Scripts\python tools\aplicar_reglamento.py quimica-v3.1 --taller 2 --confirmar
```

### Paso 7. Usarlo desde otros equipos o el celular (misma red)
Todos los equipos (el PC servidor, otros PC y los celulares) deben estar en **la misma red**. Hay dos casos:

| | Caso A: Wi-Fi de casa o del laboratorio | Caso B: datos compartidos del celular |
|---|---|---|
| Cómo | El PC (por Wi-Fi o cable) y los celulares en el mismo router | Un celular activa *Punto de acceso / Compartir internet*; el PC y los demás se conectan a ese Wi-Fi |
| IP típica del PC | `192.168.1.x`, `192.168.0.x` o `10.x.x.x` | Android: `192.168.43.x` u otra `192.168.x.x` (p. ej. `192.168.158.129`); iPhone: `172.20.10.x` |
| Cuándo usarlo | En casa | Cuando el Wi-Fi no deja que los equipos se vean (frecuente en redes de universidad) o no hay Wi-Fi |

**Qué IP usar (la del PC servidor):**
1. En el PC servidor abre PowerShell y escribe `ipconfig`.
2. Busca el adaptador **conectado a esa red**: *Adaptador de LAN inalámbrica Wi-Fi* (o *Ethernet* si va por cable)
   y copia su **Dirección IPv4**. También la muestra `iniciar.bat` del frontend en la línea *Network*.
3. No uses `127.0.0.1` (solo sirve en el propio PC), ni `169.254.x.x` (sin red), ni las de adaptadores virtuales
   (*vEthernet*, *VirtualBox*, *WSL*).
4. En los demás equipos abre `http://ESA-IP:5173` (o `https://ESA-IP:5173` con HTTPS, paso 7b). La web encuentra
   sola el backend en la misma IP, puerto 8000.

**Una sola vez por PC servidor**, en PowerShell **como administrador** (clic derecho en PowerShell → *Ejecutar como
administrador*). Esto abre los puertos también en redes "públicas", que es como Windows suele clasificar el punto
de acceso de un celular:
```powershell
New-NetFirewallRule -DisplayName "SafeVision" -Direction Inbound -Protocol TCP -LocalPort 8000,5173 -Action Allow -Profile Private,Public
```

**Al cambiar de red** (de A a B o al revés) la IP cambia: cierra las ventanas del backend y del frontend y vuelve a
abrir los `.bat` (primero el backend). Con HTTPS el certificado se renueva solo (paso 7b).

Notas del caso B:
- El video entre los equipos va por la red local del celular, no por internet: SafeVision no gasta datos móviles.
  Los equipos conectados sí pueden gastarlos en otras cosas (actualizaciones, otras apps). Algunos celulares
  exigen tener los datos activos para encender el punto de acceso.
- Si los equipos no se ven entre sí, desactiva el *aislamiento de clientes* del punto de acceso (si la opción
  existe) o prueba con otro celular.
- El celular que comparte la red también puede usar SafeVision o ser la cámara. Se calienta y gasta batería:
  mejor tenerlo conectado al cargador.

La **cámara del navegador** de otro equipo o del celular necesita HTTPS: ver la sección siguiente.

### Paso 7b. Usar la cámara del celular u otro equipo (HTTPS)
El navegador solo permite usar la cámara con HTTPS (o en `localhost`). Para la red local:
1. Arranca con HTTPS **en lugar de** los `iniciar.bat`: primero `safevison_baken\iniciar_https.bat` y después
   `safevision-web\iniciar_https.bat`. La primera vez se crea el certificado en `safevison_baken\certs\` (fuera de
   Git; contiene claves privadas).
2. En el celular abre la IP del PC servidor (paso 7) con **https**, por ejemplo `https://192.168.1.9:5173`.
3. El navegador avisará de que la conexión no es privada. Dos opciones:
   - **Rápida:** acepta la advertencia en `https://IP:5173` y también una vez en `https://IP:8000/health`
     (el backend es otra dirección y también hay que aceptarla).
   - **Sin advertencias:** descarga `https://IP:8000/certificado` (o copia `certs\ca.crt`) e instálalo como
     certificado de autoridad. Android: *Ajustes → Seguridad → Cifrado y credenciales → Instalar certificado → CA*.
     iPhone: abrir el archivo, instalar el perfil en *Ajustes* y activarlo en
     *General → Información → Ajustes de confianza de certificados*.
4. Entra en **Estación de cámara**, crea una "cámara de navegador", elige la cámara del dispositivo y pulsa
   *Iniciar transmisión*. La vista local va a la velocidad de la cámara; al servidor solo se envían 2-5 imágenes
   por segundo. Asigna esa cámara a un taller en *Configurar reglas* para analizarla en la práctica.
5. La transmisión **sigue aunque vayas a Monitoreo u otra página** del mismo navegador: arriba se ve una barra
   verde con el botón *Detener*. Se corta al pulsar *Detener*, cerrar sesión o cerrar/recargar la página.
   Mantén el navegador abierto y la pantalla encendida: en segundo plano puede dejar de enviar. Si la estación se
   corta, la cámara queda "sin señal", no se analiza ni genera alertas, y se reconecta sola.

Si cambias de red (otro Wi-Fi o los datos del celular), cierra y vuelve a abrir `iniciar_https.bat` del backend y
después el del frontend: el backend detecta la IP nueva y renueva el certificado con la autoridad de siempre
(no hay que reinstalarla en el celular). Las IP anteriores se conservan, así que volver a la red de antes no lo renueva.

### Paso 8. Actualizar a una versión nueva
Con las dos ventanas cerradas, en PowerShell:
```powershell
cd C:\git\universidad\safevison_baken
git pull
cd ..\safevision-web
git pull
```
Después vuelve a ejecutar `instalar.bat` en las dos carpetas: instala solo lo que haya cambiado y no toca la base
de datos. Si vuelve a pedir la contraseña de `admin`, escribe cualquiera de 6 caracteres o más: como `admin` ya
existe, **no se cambia** (la ventana dice *"El usuario admin ya existe; no se modificó"*). Luego arranca como en el
paso 5.

### Paso 9. Llevar los datos de una PC a otra
La base de datos, los videos y las capturas **no están en Git**: cada PC empieza vacía. Para llevar los datos,
con el backend detenido en las dos PC, copia de `safevison_baken\` a la misma carpeta de la PC nueva:
- `safevision.db` (usuarios, laboratorios, reglas, incidencias, reportes);
- `videos\cameras\` (las cámaras de video subidas);
- `capturas\` (las evidencias de las alertas).

### Resumen de comandos (equivalentes a los .bat)
Para quien prefiera la consola. Backend, en PowerShell dentro de `safevison_baken`:
```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python tools\create_admin.py admin --full-name "Administrador Sistema"
.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Frontend, en otra ventana dentro de `safevision-web`:
```powershell
npm install
npm run dev:lan
```
Si prefieres activar el entorno (`.\.venv\Scripts\Activate.ps1`) y PowerShell lo bloquea, usa
`.venv\Scripts\activate.bat` desde `cmd`, o ejecuta una vez
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

### Paso 10. Solución de problemas
| Qué pasa | Qué hacer |
|---|---|
| `instalar.bat` dice *No se encontró Python* o `python` no se reconoce | Reinstala Python marcando *Add python.exe to PATH* y abre una ventana nueva. |
| `python` abre la Microsoft Store | Desactiva los *Alias de ejecución de aplicaciones* de Python (paso 1.4). |
| `instalar.bat` dice que la versión de Python es antigua, o `pip` falla con `No matching distribution found for numpy==...` | Instala Python 3.12 o superior, borra la carpeta `.venv` y vuelve a ejecutar `instalar.bat`. |
| `pip` se corta a mitad de la descarga | Es la conexión: vuelve a ejecutar `instalar.bat`; lo que ya se instaló no se descarga de nuevo. |
| `instalar.bat` del frontend dice *No se encontró Node.js* o la versión es antigua | Instala Node.js LTS (22 o 24) y abre una ventana nueva. |
| `ModuleNotFoundError: No module named 'app'` | Ejecuta los comandos desde la carpeta `safevison_baken` (los `.bat` ya lo hacen). |
| La web dice *Error al conectar con el servidor* | La ventana del backend (`iniciar.bat`) debe seguir abierta. Desde otro equipo: regla del firewall (paso 7). |
| Olvidé la contraseña de `admin` | Con el backend detenido: `.venv\Scripts\python tools\create_admin.py admin2` crea otro administrador; entra con él y cambia la contraseña de `admin` en *Usuarios y locales*. |
| El celular no abre la página | Misma red Wi-Fi, regla del firewall y aislamiento de clientes del punto de acceso (paso 7). |
| La cámara del celular no aparece o el navegador no la permite | Hace falta HTTPS: usa los `iniciar_https.bat` (paso 7b). |
| `iniciar_https.bat` del frontend dice *No se encontró el certificado* | Arranca antes `safevison_baken\iniciar_https.bat`, y revisa que las carpetas se llamen exactamente como en el paso 2. |
| Una cámara de video no carga en otra PC | Copia el archivo a `videos\cameras\` (paso 9) o vuelve a subir el video. |
| *Puerto ocupado* o `address already in use` | Ya hay otra ventana del backend o del frontend abierta: ciérrala, o el proceso que use el puerto 8000 o 5173. |
| El análisis va lento | Normal en PC sin GPU con varias cámaras: ver *Rendimiento* y *PC con GPU NVIDIA* más abajo. |

## Configuración avanzada

### Configuración opcional
Las variables están documentadas en `.env.example`. Copia ese archivo como `.env` (en la carpeta del backend) y
completa lo que necesites: el servidor lo lee al arrancar. También se pueden definir en el sistema o con `set` en
`iniciar.bat`; esas tienen prioridad sobre el `.env`. El `.env` no se sube a Git. Las más útiles:
- `SAFEVISION_MAX_FPS`: análisis por segundo y cámara. **Sin definir, es automático**: al iniciar la primera
  práctica se cronometra el análisis en ese PC (2 en un PC lento, 3-4 con una CPU potente, 5 con GPU). El equipo
  detectado y el límite se ven en el control de práctica. Pon un número solo para fijarlo a mano.
- `SAFEVISION_IMGSZ`: tamaño de imagen para YOLO (480 por defecto desde el 2026-11-12; antes 640). Con los
  videos etiquetados del equipo, 480 y 640 dan exactamente las mismas faltas y falsas alarmas, y 480 es más rápido.
- `SAFEVISION_ANALISIS_SIMULTANEOS`: cámaras que analizan a la vez. **Sin definir, es automático** (ver
  abajo). Pon un número solo para fijarlo a mano.
- `SAFEVISION_ESCALAR_MIN`: minutos sin respuesta antes de avisar al administrador (1 por defecto desde el
  2026-11-29; antes 5, demasiado para una práctica).
- `SAFEVISION_SESION_HORAS`: horas que dura la sesión de un usuario (10 por defecto).

### Notificaciones por Telegram
Las alertas de EPP pueden llegar al celular de los encargados por Telegram. Es opcional: si está apagado o falta el
token, SafeVision funciona igual y no envía nada.

**Qué se envía** (solo texto: nunca capturas ni rostros):
- **Alerta nueva** al grupo del laboratorio:
  `⚠️ INC-00123 · Laboratorio de Química · Cámara Mesa 2` / `Faltan: Guantes, Lentes · Gravedad: ALTO · 16:42` /
  `Valide la alerta en SafeVision.` Si hay varias alertas seguidas en el mismo laboratorio, van juntas en un solo
  mensaje (como máximo uno cada 30 s): Telegram limita los mensajes por minuto en un grupo.
- **Alerta sin validar** pasado `SAFEVISION_ESCALAR_MIN` (1 min), en privado, con el laboratorio y el código: al
  chat de `TELEGRAM_CHAT_ADMIN` y a cada usuario con su **ID de Telegram** guardado en **Usuarios** (el administrador
  recibe las de todos los laboratorios; el encargado, solo las del suyo). Un mismo chat recibe un solo mensaje.
  Cada alerta se avisa una sola vez. A partir de `TELEGRAM_ANTIGUA_MIN` (5 min) una alerta se considera
  antigua y ya no se avisa: tras un apagón o al activar Telegram no llega una avalancha de avisos viejos.
- **Inicio y fin de cada práctica** al grupo del laboratorio.
- El nombre de la persona identificada **no** se incluye, salvo con `TELEGRAM_INCLUIR_NOMBRE=true`.

**Configurarlo paso a paso:**
1. **Crear el bot.** En Telegram, abre **@BotFather**, envía `/newbot`, elige un nombre y un usuario que termine en
   `bot`. BotFather responde con el **token** (algo como `7012345678:AAH...`). Es secreto: no lo compartas.
2. **Crear el `.env`.** Copia `.env.example` como `.env` en la carpeta del backend y completa:
   ```
   TELEGRAM_ACTIVO=true
   TELEGRAM_BOT_TOKEN=7012345678:AAH...
   TELEGRAM_CHAT_ADMIN=123456789
   ```
3. **Obtener el chat_id de un grupo** (uno por laboratorio):
   - Crea el grupo con los encargados y **agrega el bot** como miembro.
   - Escribe cualquier mensaje en el grupo (por ejemplo `/hola`). Si el bot no lo ve, en @BotFather usa
     `/setprivacy`, elige el bot y ponlo en `Disable`; luego escribe de nuevo.
   - Abre en el navegador `https://api.telegram.org/bot<TOKEN>/getUpdates` (con tu token) y busca
     `"chat":{"id":-100...`. Ese número (con el signo menos) es el **chat_id** del grupo.
4. **Obtener tu chat_id personal** (para `TELEGRAM_CHAT_ADMIN` o el ID de Telegram de un usuario): escríbele al bot
   en privado (`/start`) y busca en la misma página `getUpdates` el `"chat":{"id":...` de tu mensaje (un número
   positivo). Otra forma: escribir a `@userinfobot`. Es un número, no el `@usuario`, y la persona debe haber pulsado
   **Iniciar** en el bot (Telegram no deja que un bot escriba primero).
5. **Reinicia el backend** para que lea el `.env`.
6. En SafeVision, como administrador: **Configurar Reglas**, elige el laboratorio y, en **Avisos por Telegram**,
   pega el chat_id del grupo (con el signo menos), **Guardar** y **Enviar mensaje de prueba**: la pantalla dice si
   llegó o el error de Telegram (por ejemplo `chat not found` si el bot no está en el grupo). Al crear un
   laboratorio nuevo se configura ahí mismo. **Bitácora > Notificaciones** muestra todos los laboratorios, quién
   recibe avisos en privado y los avisos enviados o fallidos.
7. Opcional: en **Usuarios**, edita a cada encargado o administrador y guarda su **ID de Telegram**; el botón
   **Enviar mensaje de prueba a su Telegram** confirma que le llega.

Si después se nombra administrador a alguien en el grupo o se cambia su configuración, Telegram puede convertirlo
en **supergrupo** y darle un número nuevo que empieza con `-100`. Si los mensajes dejan de llegar, repite el
`getUpdates` y guarda el número nuevo.

Otras opciones: `TELEGRAM_AGRUPAR_SEG` (segundos entre mensajes de un laboratorio, 30). Los envíos van en segundo
plano con un timeout de 5 s y un reintento, así nunca frenan el análisis de video. Los cambios de chat quedan en la
bitácora.

### Rendimiento: por qué una cámara va lenta
El video de todas las cámaras va siempre fluido; lo que se reparte es el **análisis** (recuadros y alertas).
Las cámaras de la práctica se **turnan** (`app/modules/ai_vision/turnos.py`): solo unas pocas analizan a la
vez. Primero va cualquier cámara que lleve 4 s sin analizarse; después, la cámara ampliada en Monitoreo
(como máximo 1 de cada 3 turnos); si no, la que más espera.

**Cuántas analizan a la vez se decide solo en cada PC** (`performance.plan_analysis`), al iniciar la primera
práctica tras arrancar el backend (unos segundos más esa vez): se cuentan los núcleos físicos, se miden 1, 2
y hasta núcleos ÷ 4 análisis a la vez (con GPU, hasta 2), y se usa lo que más rinda. Hay una copia del
modelo de EPP por análisis simultáneo. La decisión se ve en el control de práctica y en
`GET /modules/ai_vision/rendimiento`. Medido el 2026-11-12 con 5 videos en un PC de 2 núcleos sin GPU:
todas a la vez, 0.20 análisis/s por cámara (y 0.04-0.08 al ampliar una); de 1 en 1, 0.36/s con pausas de
hasta 11 s; con 2 a la vez (lo que eligió solo), ~0.55/s por cámara, ninguna espera más de ~2.5 s y la
ampliada se analiza cada ~1.3 s.
El motor confirma una falta con 8 s de muestras dentro de una ventana de 12 s, así que funciona igual con
una muestra cada 0.5 s o cada 4.5 s. Para más cámaras: asigna al taller solo las que se usan o usa una GPU.

### PC con GPU NVIDIA (opcional, mucho más rápido)
`requirements.txt` instala PyTorch para CPU. Con una GPU NVIDIA y el `.venv` activado:
```powershell
python -m pip install --force-reinstall torch torchvision --index-url https://download.pytorch.org/whl/cu128
```
Elige la versión de CUDA en https://pytorch.org. Ultralytics usa la GPU automáticamente y SafeVision sube solo el
límite de análisis. Si el PC tiene GPU NVIDIA pero PyTorch es el de CPU, el control de práctica lo avisa.

### Lo que no está en Git, y por qué
- `safevision.db` (base local), `capturas\`, `videos\`, `grabaciones\` y `yolo11n-pose.pt`: son datos locales,
  material de prueba o archivos que se descargan solos. Cada PC tiene su propia base, y `instalar.bat` crea el
  administrador.
- Para llevar los datos a otro PC, copia `safevison_baken\safevision.db` con el backend detenido. Las cámaras de video
  se encuentran aunque el proyecto esté en otra carpeta, si copias también `videos\cameras\`.
- `modelos_rostro\`: modelos del reconocimiento facial (ver la sección siguiente).
- **Sin internet**: `instalar.bat` descarga `yolo11n-pose.pt` y `modelos_rostro\` (con `tools\descargar_modelos.py`,
  que solo baja lo que falta). Después de instalar, SafeVision no necesita internet. Si instalas sin conexión,
  copia esos archivos desde un PC donde ya funcione. SafeVision no hace ninguna otra conexión a internet
  (`app/__init__.py` pone `YOLO_OFFLINE=1`, que evita la comprobación de conexión y las estadísticas de Ultralytics).

### Reconocimiento facial: modelos de rostro
El registro de personas (página **Personas**) usa dos modelos oficiales de OpenCV, sin entrenar nada. No están en Git
(SFace pesa ~37 MB). `instalar.bat` los descarga solo del repositorio [opencv_zoo](https://github.com/opencv/opencv_zoo)
a `safevison_baken\modelos_rostro\`. Para descargarlos aparte (por ejemplo, en una instalación anterior):

```powershell
python tools\descargar_modelos.py
```

El script comprueba los tamaños (YuNet ~227 KB, SFace ~37 MB) y rechaza los punteros de Git LFS (archivos de pocos
bytes que no sirven). Sin estos archivos SafeVision funciona igual, pero la página
Personas avisa de que el reconocimiento no está disponible.

Parámetros (variables de entorno, valores por defecto en `app/core/config/rostros.py`):

| Variable | Por defecto | Qué hace |
|---|---|---|
| `SAFEVISION_ROSTRO_UMBRAL` | 0.363 | Similitud coseno mínima para reconocer. Más alto = menos confusiones y más "Sin identificar". |
| `SAFEVISION_ROSTRO_PISO_PX` | 40 | Registro: piso de seguridad; con menos píxeles no queda detalle para reconocer (cámaras de baja resolución). |
| `SAFEVISION_ROSTRO_PROPORCION_MIN` | 0.10 | Registro: el rostro debe ocupar al menos esta parte del lado corto de la imagen (más lejos = rechazo). No depende de la resolución. |
| `SAFEVISION_ROSTRO_PROPORCION_MAX` | 0.70 | Registro: como máximo esta parte (más cerca, el rostro se corta y el detector pierde confianza). |
| `SAFEVISION_ROSTRO_PUNTAJE` | 0.70 | Facilidad de detección: confianza mínima del detector para aceptar una muestra. |
| `SAFEVISION_ROSTRO_NITIDEZ` | 40 | Nitidez mínima del rostro alineado a 112×112 (no depende de la resolución); menos = borrosa. |
| `SAFEVISION_ROSTRO_OTRO_RATIO` | 0.6 | Otro rostro impide la muestra solo si es al menos así de ancho que el principal (las caras del fondo no cuentan). |
| `SAFEVISION_ROSTRO_MIN_PX` | 80 | Práctica y "Probar": ancho mínimo en píxeles para intentar reconocer (SFace necesita detalle). |
| `SAFEVISION_ROSTRO_MODO_PRUEBA` | 0 | 1 = acepta cualquier muestra con un rostro y guarda lo que diría el filtro normal. Solo para calibrar. |
| `SAFEVISION_ROSTRO_MUESTRAS` | 5 | Muestras por persona. |
| `SAFEVISION_ROSTRO_BUSQUEDA_S` | 15 | Segundos buscando a una persona perdida antes de marcarla PERDIDO. |
| `SAFEVISION_TRACK_BUFFER_S` | 10 | Segundos que el seguimiento conserva a una persona tapada sin cambiarle el número. |

Cada intento de captura (muestras aceptadas y rechazadas, y pruebas de reconocimiento) queda en la tabla
`lab_rostro_capturas` con su contexto: quién, persona, origen, cámara, tamaño de la imagen, medidas del rostro,
decisión, motivo y umbrales vigentes. El administrador lo consulta en `GET /modules/reglas_lab/personas/capturas`.

Privacidad: solo se guarda la huella (128 números), nunca la foto. Sin consentimiento no se captura ni se reconoce a
nadie, y al retirar el consentimiento, desactivar o eliminar a una persona se borran sus huellas.

## Pruebas automáticas
Con el `.venv` activado (`.venv\Scripts\activate`):
```powershell
python -m unittest discover -s tests -t .
```
Usan una base SQLite temporal y no modifican `safevision.db`. La prueba del umbral con YOLO real se omite si faltan
`best.pt` o `videos\videoplayback.mp4`.

## API
La documentación interactiva de la API está en http://localhost:8000/docs (con el backend arrancado).

### Usuarios
No hay registro público: solo un administrador autenticado crea (`POST /modules/auth_db/users`) o modifica
(`PATCH /modules/auth_db/users/{username}`) usuarios; por ahora, desde http://localhost:8000/docs.
`tools\create_admin.py` crea un administrador sin tocar los existentes. La contraseña se pide por teclado o se lee de
`SAFEVISION_ADMIN_PASSWORD`.

### Base de datos
Por defecto es `safevison_baken\safevision.db` y se crea sola al arrancar. `LOCAL_DATABASE_URL` permite usar otra,
por ejemplo `sqlite:///C:/ruta/otra.db`. `python -m app.setup_db` **borra** la base y la recrea con datos semilla:
no lo uses sobre datos que quieras conservar.

## Detalles de red (LAN, CORS, Vercel)
- CORS acepta el propio equipo y las IP privadas (192.168.x.x, 10.x.x.x y 172.16-31.x.x). Para otros orígenes, como
  un dominio de Vercel o de un túnel: `SAFEVISION_CORS_ORIGINS=https://a.example,https://b.example`.
  `SAFEVISION_CORS_LAN=0` desactiva los orígenes de la LAN.
- La cuadrícula de Monitoreo pide una imagen por segundo por cámara (`GET /modules/ai_vision/snapshot/{id}`) y solo
  la cámara ampliada usa video continuo, para no agotar las ~6 conexiones por servidor del navegador.
- Una web en Vercel (HTTPS) **no** puede usar este backend por `http://`, porque el navegador bloquea el contenido
  mixto. Haría falta un túnel HTTPS; se deja para cuando la seguridad esté cerrada.

## Objetivos
- Automatizar la detección de EPP mediante el procesamiento de video.
- Mantener una bitácora de auditoría detallada de las actividades en los laboratorios.
- Proporcionar una plataforma centralizada para la gestión de usuarios (Administradores y Encargados).
- Integrar visión artificial de alto rendimiento en el backend para un análisis eficiente.

## Arquitectura Técnica
- **Backend:** Python + FastAPI (Modular y desacoplado).
- **Motor de IA:** YOLO con el modelo entrenado `best.pt` para detectar guantes, gafas, bata de laboratorio y personas.
- **Base de Datos:** SQLAlchemy (SQLite para desarrollo inicial) con persistencia de logs de auditoría.
- **Seguridad:** Autenticación mediante JWT (JSON Web Tokens).
- **Frontend:** React + Vite (`safevision-web`), servido en la red local; dibuja los recuadros del motor sobre el video.

## Capacidades de Video
- **Procesamiento de Archivos:** Soporte para carga y análisis de archivos `.mp4`.
- **Transmisión en Vivo:** Capacidad para procesar flujos de video desde cámaras conectadas al equipo servidor.
- **Registro desde el frontend:** En Monitoreo se pueden registrar cámaras RTSP/HTTP o cargar videos para reproducirlos como streams procesados. Los videos se guardan en `videos/cameras/` y el límite por archivo es 500 MB.

## Estructura del Backend (Resumen)
Cada archivo hace una sola tarea. Un módulo grande es una carpeta (paquete) y su `__init__.py` explica qué hay en
cada archivo. En cada carpeta, `router.py` solo une los routers de esa parte (`router_*.py`, uno por recurso);
la lógica está en `servicio.py`, el formato de las respuestas en `respuestas.py` y los datos de entrada en
`schemas.py`. Las URL de la API no cambiaron.

- `app/main.py`: aplicación FastAPI (rutas, CORS y lo que se hace al arrancar).
- `app/core/`: `config/` (variables de entorno por área: red, rostros, análisis, Telegram), seguridad (JWT),
  `database.py` (conexión SQLite y `get_db`), permisos, bitácora y latido del servidor.
- `app/modules/auth_db/`: usuarios, roles, inicio de sesión y bitácora (`router_sesion.py`, `router_usuarios.py`,
  `router_bitacora.py`, `servicio.py`).
- `app/modules/ai_vision/`: video y cámaras:

  ```
  ai_vision/
  ├── services/      procesador de video: modelos.py (preparar modelos), captura.py (abrir cámaras y repartir
  │                  el video), analisis.py (análisis en la práctica), estado.py, fuentes.py, ajustes.py
  ├── camaras/       rutas de cámaras: listado, alta, gestión, estado de cada cámara y videos subidos
  ├── rostros/       reconocimiento facial: modelos.py, comparacion.py, huellas.py, diagnostico.py
  ├── router_video.py, router_websockets.py   video MJPEG, miniaturas, recuadros en vivo y estación
  └── detectors.py, performance.py, turnos.py, video_files.py, browser_ingest.py
  ```
- `app/modules/reglas_lab/`: cumplimiento de EPP en los laboratorios:

  ```
  reglas_lab/
  ├── models/            tablas, un archivo por submódulo (laboratorios, practicas, incidencias, personas...)
  ├── comun.py           permisos sobre un laboratorio, fechas UTC, tipos comunes
  ├── inicializacion.py  crea tablas, añade columnas nuevas y carga el catálogo inicial al arrancar
  ├── router.py          une los routers de los submódulos (/modules/reglas_lab)
  ├── cumplimiento/      motor/ (¿lleva el EPP cada persona?), identidad/ (quién es cada persona) y overlay.py
  ├── laboratorios/      laboratorios, protocolos en PDF, catálogo de EPP, locales y reglamentos
  ├── practicas/         iniciar/finalizar práctica: monitoreo.py (análisis), sesiones.py, reglas_practica.py,
  │                      reanudacion.py, participantes.py
  ├── incidencias/       alertas: servicio.py (registro automático y agrupación), validación y capturas
  ├── personas/          registro, muestras de rostro y prueba del reconocimiento
  ├── notificaciones/    Telegram: cliente, cola de envíos, textos, alertas nuevas, sin validar, prácticas
  └── reportes/          reporte SST (reporte.py), emisión y verificación
  ```
- `tools/`: utilidades (crear administrador, aplicar reglamento, grabar y evaluar detecciones de videos).
- `tests/`: pruebas automáticas.

## Módulo de reglas de laboratorio
El módulo `app/modules/reglas_lab/` persiste talleres, equipos EPP requeridos, asignaciones a cámaras reales e incidencias. Al iniciar el backend crea las tablas y, solo si aún no existen talleres, carga los talleres iniciales y vincula las cámaras activas según su área (`QUIMICA` o `FISICA`).

Rutas principales, protegidas con JWT:
- `GET /modules/reglas_lab/configuration`: talleres, catálogo EPP y cámaras disponibles.
- `POST /modules/reglas_lab/workshops` y `PUT /modules/reglas_lab/workshops/{id}/configuration`: crear talleres y guardar cámaras/EPP requeridos.
- `POST /modules/reglas_lab/equipment`: ampliar el catálogo EPP (solo administrador).
- `GET/POST /modules/reglas_lab/incidents`: consultar (filtros `start`/`end` con zona horaria, `session_id`, `limit`) y registrar incidencias.
- `POST /modules/reglas_lab/incidents/{id}/review`: confirmar (con la acción tomada) o descartar una alerta. Es la única forma de cambiar su estado.

Cada regla de un taller puede guardar su código y gravedad según el reglamento (`rules` en `PUT .../configuration`); si faltan, se usan `missing_code` e `impact` del catálogo. Los EPP sin detector (`model_class` vacío), como botas o vestimenta, se marcan como verificación manual y nunca generan alertas.

Para aplicar la regla base de un reglamento revisado (por ahora `quimica-v3.1`) a un taller:

```powershell
python tools/aplicar_reglamento.py                                   # lista talleres
python tools/aplicar_reglamento.py quimica-v3.1 --taller 2            # muestra el cambio
python tools/aplicar_reglamento.py quimica-v3.1 --taller 2 --confirmar
```

### Monitoreo continuo (una práctica activa)
- `POST /modules/reglas_lab/workshops/{id}/monitoring/start`: analiza todas las cámaras del taller **aunque nadie tenga abierta la página de Monitoreo**. Personas y puntos clave con `yolo11n-pose.pt` (se descarga solo la primera vez), EPP con `best.pt`.
- `POST .../monitoring/stop` y `GET .../monitoring`: detener y consultar el estado (análisis hechos, alertas, espectadores).
- Cada falta confirmada por el motor crea una incidencia `PENDIENTE` del sistema, con el código de regla vigente y una captura en `capturas/` (ignorada por Git) con la cabeza de **todas** las personas cubierta. El video no se graba: solo se escribe esa captura.
- `GET /modules/reglas_lab/incidents/{id}/capture`: la captura, solo para quien puede ver ese taller.
- Las reglas se leen al iniciar el monitoreo; si se cambian, detener e iniciar de nuevo.
- Si una alerta sigue pendiente más de `SAFEVISION_ESCALAR_MIN` minutos (por defecto 1), se marca para el administrador (y se le avisa por Telegram si está configurado); nunca se confirma sola.
- Cada incidencia tiene un código correlativo, `INC-00123` (el número es su id). Las anteriores al 2026-11-29 conservan su código con fecha, porque figura en reportes ya emitidos.
- Las cámaras en vivo (webcam, RTSP) se reconectan solas hasta 2 minutos; durante el corte no se analiza ni se generan alertas.
- `SAFEVISION_CAPTURE_DIR` cambia la carpeta de capturas. **Al probar con una copia de la base, usa siempre otra carpeta**: borrar o descartar en la copia borraría las capturas reales.
- Las incidencias, faltas y capturas se conservan siempre: iniciar o detener una práctica no borra nada (la antigua fase de prueba con `clear_previous` se eliminó el 2026-11-12). Solo al **descartar** una alerta se borran sus imágenes.

### Cómo decide el motor (revisión del 2026-11-12)
- **Umbral del detector:** durante la práctica el EPP se detecta con 0.25, el umbral con que se calibró el
  motor. El umbral de cada cámara (0.5 por defecto) solo afecta a los recuadros de la vista. Antes se usaba
  el de la cámara y se perdían el 20-35 % de las detecciones de EPP, que el motor contaba como "no lo lleva".
- **Bata por color:** el detector mide qué parte del torso es blanca o gris clara (`torso_light`). Torso
  oscuro (< 0.3): la "bata" detectada es otra prenda y no cuenta. Torso cubierto y claro (≥ 0.8): bata puesta,
  sin mirar la confianza del modelo. Entre ambos: bata abierta (falta leve). Si el modelo no ve la bata pero
  el torso es claro, esa imagen no cuenta como prueba de que falte. Medido: sin bata 0.00-0.04, bata abierta
  0.48-0.85, cerrada 0.86-1.00. Una camisa blanca sin bata puede pasar por bata.
- **Personas parciales:** con pose, una persona solo se evalúa si se ve al menos un hombro (los primeros
  planos de manos o de cara se ignoran).
- **Lentes:** `best.pt` casi no detecta lentes puestos (4 de 78 imágenes en los videos del equipo); sus
  alertas tienen muchas falsas alarmas hasta reentrenar el modelo.
- Para calibrar: `tools/record_detections.py` (graba detecciones, ya con el color del torso),
  `tools/agregar_color_torso.py` (añade el color a grabaciones anteriores) y `tools/evaluate_labels.py`
  (compara con tramos etiquetados en `grabaciones/*.labels.json`).

### Reporte SST
- `GET /modules/reglas_lab/report?start=...&end=...` (opcional `campus_id`, `workshop_id`): resumen del periodo `[start, end)`
  calculado con las incidencias guardadas (alertas, confirmadas, falsas alarmas, pendientes, faltas por gravedad y por EPP,
  tiempo medio de respuesta), resultados por laboratorio y bitácora (hasta 300 filas). Las fechas llevan zona horaria: la
  web envía el inicio y el fin del día en su hora local. El encargado solo obtiene su laboratorio.
- Incluye una huella SHA-256 del contenido (sin la hora de emisión): si una alerta del periodo cambia, la huella cambia.
  La lógica está en `app/modules/reglas_lab/reportes/reporte.py`.
- El EPP exigido de cada laboratorio sale de la copia de reglas que guarda cada práctica (lo que se exigía entonces); si en
  el periodo no hubo prácticas con copia, se usa la configuración actual (`required_equipment_source = ACTUAL`).
- `POST /modules/reglas_lab/reports`: emite el reporte (la web lo hace al abrir el documento). Queda guardado en `lab_reports`
  con su código, periodo, laboratorios, responsable SST y huella. `GET /reports` los lista y `GET /reports/{code}/verify`
  lo recalcula y dice si la huella sigue coincidiendo.

Las incidencias admiten clase/confianza YOLO y `bounding_box` (`[x1, y1, x2, y2]`) con dimensiones del frame. Estos campos quedan persistidos para que la interfaz pueda recuperar los datos al dibujar cajas propias. Las cámaras con incidencias históricas no se pueden eliminar.
