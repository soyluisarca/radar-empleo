# Radar de empleo remoto para LATAM

Un motor en Python que barre fuentes públicas de vacantes remotas y deja pasar solo las que encajan con el perfil de un candidato de LATAM. Corre a diario con cron, no tiene dependencias externas y todo su resultado es texto (markdown, CSV y JSON) que puedes leer a mano.

El problema que ataca es muy concreto: muchos tableros prometen "remoto" y luego piden residencia en EE.UU., Canadá u otro país. Este motor lee el texto de cada vacante, descarta las que no son elegibles para alguien en México/LATAM y ordena lo que sobre por qué tanto se parece al perfil.

## Qué hace

Barre siete fuentes de vacantes remotas (RemoteOK, Remotive, Jobicy, Himalayas, We Work Remotely, LinkedIn y una lista de tableros de empresas vía sus ATS), normaliza todo a una misma forma y lo deduplica por empresa + puesto. Después aplica una batería de filtros duros (los "gates") y, a las que sobreviven, les calcula un score de encaje contra el perfil del candidato.

El resultado es un reporte con las vacantes ordenadas por semáforo de frescura y por score, más un embudo que explica por qué se descartó cada cosa. No inventa datos: si una fuente no publica salario, la columna dice `no publicado`.

## Cómo se ve

Tres filas de ejemplo, tomadas de una corrida real:

| Empresa | Puesto | Ubicación | Días | Score |
|---------|--------|-----------|------|-------|
| Dropbox | Product Support Representative | Remote - Mexico City, Mexico | 1 | 51 |
| MongoDB | Operations Specialist, Technical Services | Mexico City | 57 | 94 |
| Stripe | Fraud Operations Team Lead | Mexico City | 256 | 72 |

La columna **Días** es la antigüedad desde que se publicó. Las que pasan de 3 días se marcan como *fuera de ventana* (rojo): siguen existiendo, pero conviene revisarlas antes de invertir tiempo, porque pueden estar ya cerradas.

## La versión web

`exportar_web.py` convierte una corrida en un catálogo estático para navegador: `web/data/vacantes.json` más una página que filtra en el cliente, sin backend ni base de datos. Se eligió así a propósito: el archivo se regenera con cada corrida y el sitio se sirve como estático.

Corrida del 14 de diciembre de 2026: **669 vacantes exportadas** de las 10,936 crudas, repartidas en once familias por título. Desde México pasan 443; desde el resto de LATAM, 359.

Lo que hay que saber antes de usarla: la cobertura está sesgada. El 82% del catálogo viene de la lista de 71 pizarras de empresas incluidas a mano, y diez empresas concentran el 70% de las vacantes. Sirve para trabajo remoto en USD en empresas globales de tecnología; no representa el mercado laboral local ni las pymes sin ATS público. El sesgo está documentado y medido, no escondido.

`demo/` es el primer prototipo visual, hecho antes de `web/`. Se conserva como referencia de la evolución; la versión que cuenta es `web/`.

## Por qué existe

Quien busca trabajo remoto desde LATAM se topa una y otra vez con lo mismo: una vacante que dice "Remote", y al leer las letras chiquitas dice *"must be based in the United States"*. Filtrar eso a mano, fuente por fuente, todos los días, no escala. Este motor hace ese primer recorte de forma automática y deja solo lo que de verdad es elegible, ordenado por encaje.

## Cómo funciona el embudo

Cada vacante pasa por los gates en orden. Si falla uno, se corta ahí y se registra el motivo. En orden:

1. **Ubicación / país** — descarta lo que apunta a EE.UU., Canadá, Europa, Asia u otro país que no es México/LATAM. Incluye leer `Headquarters:` del texto cuando la ubicación es genérica como "Anywhere".
2. **Remoto declarado** — pasa si la ubicación dice remoto, o si es CDMX/Edomex (presencial u híbrido también vale ahí).
3. **Idioma** — descarta lo que pide un idioma distinto del español/inglés.
4. **Familia de título** — solo soporte, operaciones o evaluación de IA. Fuera quedan ventas, ingeniería, RR.HH., finanzas, legal, etc.
5. **Presencial sin sede** — un presencial/híbrido solo sirve si es CDMX o el área conurbada del Edomex.
6. **Horario de salida** — si el horario declarado termina después de las 17:00 hora local, muere. Si no se declara horario, pasa pero se avisa como riesgo.
7. **Turnos** — descarta nocturnos, rotativos y "disponibilidad amplia" (noches + fines de semana).
8. **Años** — descarta peticiones de más de 10 años de experiencia, cuando es un requisito real del candidato (no cuando habla de la edad de la empresa).
9. **Ventas** — descarta "sales", outbound, cold calling, comisiones por cuota.
10. **Paga** — si se publica un piso salarial por debajo del mínimo configurado, muere. Si no se publica, pasa.
11. **ATS** — verifica el país real en el sistema del empleador cuando hay URL de ATS.

## Resultados de una corrida real

Corrida del 12 de diciembre de 2026:

| Etapa | Vacantes |
|-------|---------:|
| Crudas de las fuentes | 10,931 |
| Únicas (tras deduplicar) | 8,601 |
| Descartadas por los filtros | 8,575 |
| Pasan todos los filtros | 24 |
| Frescas dentro de la ventana de 72 h | 1 |

(2 vacantes más se excluyeron por estar ya aplicadas.)

El embudo de descartes, con sus 12 motivos:

| Motivo | Conteo |
|--------|-------:|
| País no elegible | 6,970 |
| No declara remoto | 577 |
| Título fuera de familia | 406 |
| Presencial/híbrido sin sede CDMX/Edomex | 389 |
| Título fuera de perfil | 206 |
| Pide otro idioma | 10 |
| La vacante se basa en otro país | 6 |
| El ATS la ubica en otro país | 4 |
| Presencial fuera de CDMX | 3 |
| Turnos nocturnos o rotativos / disponibilidad amplia | 2 |
| Termina después de 17:00 | 1 |
| Años irreales | 1 |
| **Total** | **8,575** |

La suma de los 12 motivos da exactamente 8,575, igual que las descartadas. El "país no elegible" se lleva la enorme mayoría: es el filtro que más trabaja, porque el mayor ruido de los tableros "remotos" es justamente la elegibilidad de país.

## Instalación

Requiere Python 3.9 o más nuevo. Sin dependencias externas: todo es biblioteca estándar.

```bash
git clone https://github.com/soyluisarca/radar-empleo
cd radar-empleo
```

## Uso

1. Copia el perfil de ejemplo y edítalo con tus datos:

   ```bash
   cp perfil.ejemplo.json perfil.json
   ```

2. Corre el motor:

   ```bash
   python3 radar_empleo.py
   ```

   Opciones: `--perfil RUTA` para usar otro perfil, `--extra archivo.json` para sumar vacantes capturadas a mano, `--sin-linkedin` para omitir esa fuente, `--help` para ver la ayuda. Sin argumentos usa `perfil.json` del directorio del script; también puedes apuntar con la variable de entorno `RADAR_PERFIL`.

3. Corre las pruebas:

   ```bash
   python3 pruebas/bateria_radar.py
   ```

Los resultados se guardan en `corridas/` como `.md` (reporte legible) y `.json` (datos completos de la corrida).

## Límites conocidos

- Depende de que las fuentes públicas respondan. Si una fuente cambia su API o la bloquea, esa parte del barrido sale vacía esa vez; el resto sigue.
- La elegibilidad de país se deduce del **texto** de la vacante. Puede fallar: algunas vacantes son ambiguas o mienten en la etiqueta, así que conviene leer las letras chiquitas de las finalistas.
- Las fechas del ATS vienen del proveedor. Si el proveedor reporta mal la fecha de publicación, el semáforo de frescura hereda ese error.
- Si una fuente no publica salario, la columna dice `no publicado`. El motor nunca rellena ese dato.
- El score es una heurística de encaje por palabras clave, no una predicción de que te vayan a contratar. Sirve para ordenar, no para decidir solo.
- La cobertura no es neutral: la lista de empresas la eligió una persona. Ver la sección de la versión web para los números del sesgo.
- Las vacantes viejas no se pueden dar por cerradas ni por abiertas. En una muestra de 60 con más de 90 días, ninguna mostraba aviso de cierre, pero eso solo dice que la URL sigue viva.

## Licencia

MIT. Ver [LICENSE](LICENSE).
