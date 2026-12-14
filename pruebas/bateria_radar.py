import importlib.util, json, os
from importlib.machinery import SourceFileLoader

# Ruta al motor: sube de pruebas/ a la raiz del repo. Funciona con `python3 pruebas/bateria_radar.py`
# desde la raiz del repo y tambien desde cualquier cwd (sin rutas absolutas).
AQUI = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(os.path.dirname(AQUI), "radar_empleo.py")
loader = SourceFileLoader("r", P)
s = importlib.util.spec_from_loader("r", loader)
r = importlib.util.module_from_spec(s)
loader.exec_module(r)

def mk(ubi="", desc="", titulo="Specialist", empresa="X"):
    return {"ubicacion": ubi, "desc": desc, "titulo": titulo, "empresa": empresa,
            "url": "", "fecha": "", "salario": "", "moneda": "", "fuente": "test"}

fails = []
def chk(nombre, got, esperado):
    ok = got == esperado
    if not ok:
        fails.append(nombre)
    print(f"{'OK  ' if ok else 'FALLA'} {nombre:52} got={got} esp={esperado}")

print("== B1 gate_salida ==")
chk("B1 '9:00 AM to 6:00 PM PST'", r.gate_salida(mk(desc="9:00 AM to 6:00 PM PST"))[0], False)
chk("B1 '9:00 AM - 5:00 PM Eastern Time'", r.gate_salida(mk(desc="9:00 AM - 5:00 PM Eastern Time"))[0], True)
chk("B1 '9am-5pm EST'", r.gate_salida(mk(desc="Work 9am-5pm EST"))[0], True)

print("\n== B2 gate_ubicacion ==")
chk("B2 'Remote, Canada'", r.gate_ubicacion(mk(ubi="Remote, Canada"))[0], False)
chk("B2 'Ontario, CA'", r.gate_ubicacion(mk(ubi="Ontario, CA"))[0], False)
chk("B2 'Remote - Mexico City, Mexico'", r.gate_ubicacion(mk(ubi="Remote - Mexico City, Mexico"))[0], True)

print("\n== P1 Headquarters en la descripcion ==")
chk("P1 Anywhere + 'Headquarters: Remote - USA'",
    r.gate_ubicacion(mk(ubi="Anywhere in the World", desc="Headquarters: Remote - USA. We build infra."))[0], False)
chk("P1 'Wroclaw, remote' + HQ Polonia",
    r.gate_ubicacion(mk(ubi="Wroclaw, remote", desc="Headquarters: Wroclaw, Poland"))[0], False)
chk("P1 'Anywhere' sin HQ extranjera",
    r.gate_ubicacion(mk(ubi="Anywhere in the World", desc="We are a remote-first company."))[0], True)

print("\n== B3 gate_remoto ==")
chk("B3 Naucalpan sin 'hibrido'", r.gate_remoto(mk(ubi="Naucalpan, Estado de Mexico"))[0], True)
chk("B3 CDMX", r.gate_remoto(mk(ubi="Mexico City, Mexico"))[0], True)
chk("B3 'Guadalajara, Jalisco'", r.gate_remoto(mk(ubi="Guadalajara, Jalisco"))[0], False)

print("\n== B4 gate_turnos ==")
chk("B4 'any shift, including evenings and weekends'", r.gate_turnos(mk(desc="You must work any shift, including evenings and weekends."))[0], False)
chk("B4 'rotating shifts'", r.gate_turnos(mk(desc="rotating shifts required"))[0], False)
chk("B4 dia normal", r.gate_turnos(mk(desc="Monday to Friday, standard business hours."))[0], True)

print("\n== B5 ubicacion_txt ==")
drop = "Remote - Canada: Select locations; Remote - Mexico City, Mexico; Remote - US: Select locations"
print("     ->", r.ubicacion_txt(mk(ubi=drop)))

print("\n== B7 _declara_horario ==")
chk("B7 'shift' generico", r._declara_horario("we run shifts"), False)
chk("B7 '9:00 AM to 6:00 PM PST'", r._declara_horario("9:00 AM to 6:00 PM PST"), True)

print("\n== P4 huecos conocidos (informativo, no falla) ==")
for c in ["working hours are 9 to 6 pm PST", "Office hours 9 to 6 (Central Time)", "9:00 - 19:00"]:
    print(f"     {c!r:46} -> {r.gate_salida(mk(desc=c))[0]}")

print("\n== P3 familia HR ==")
for t in ["HR Operations Team Lead", "People Operations Specialist", "Talent Acquisition Partner", "Operations Specialist"]:
    print(f"     {t!r:36} familia={r.familia_titulo(t)!r:20} gate={r.gate_titulo(mk(titulo=t))[0]}")

print("\n== P5 ventana 72h ==")
chk("P5 dias=0 no fuera ventana", r.fuera_ventana(0), False)
chk("P5 dias=3 no fuera ventana (limite)", r.fuera_ventana(3), False)
chk("P5 dias=4 fuera ventana", r.fuera_ventana(4), True)
chk("P5 dias=255 fuera ventana", r.fuera_ventana(255), True)
chk("P5 dias=None no inventa", r.fuera_ventana(None), False)

print("\n== P6 salario sin monto ==")
chk("P6 cero -> no publicado", r.salario_txt({"sal_min": 0, "sal_max": 0, "moneda": "USD"}), "no publicado")
chk("P6 None+USD -> no publicado", r.salario_txt({"sal_min": None, "sal_max": None, "moneda": "USD"}), "no publicado")
chk("P6 vacio -> no publicado", r.salario_txt({}), "no publicado")
chk("P6 con monto muestra USD", r.salario_txt({"sal_min": 3000, "sal_max": 4000, "moneda": "USD"}), "USD 3,000-4,000")

print("\nRESULTADO:", "TODO VERDE" if not fails else f"{len(fails)} FALLAS: {fails}")
