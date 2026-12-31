# CodeCycleToolkit 2.0 — estrategia y roadmap aprobado

[← Índice de documentación](README.md) · [Épica de ejecución #326](https://github.com/datacas/code-cycle-toolkit/issues/326)

**Estado:** planificación aprobada, materializada el 26 de octubre de 2026. Este documento no acredita que las capacidades previstas estén implementadas. Las issues conservan los criterios de aceptación y el estado de ejecución; las guías operativas describen el comportamiento disponible actualmente.

**Fuente:** auditoría técnica y arquitectónica, informe de planificación aprobado y cinco ajustes posteriores del propietario. Esta materialización conserva ese backlog; no constituye otra auditoría ni un rediseño. El checkout de referencia de los informes fue `aaba4527bee916d956346ff6c418804d2387305e`.

## 1. Por qué iniciamos esta evolución

CCT ya tiene una base funcional importante: skills portables, revisión independiente, findings estables, resolución y rereview, verificación mediante ejecución, runtime opcional, integración supervisada con Orca, permisos por etapa y telemetría local. La evolución parte de esa base y de las iniciativas existentes; no busca una reescritura.

La planificación identificó tres necesidades principales: expresar qué controles participarán en un ciclo y por qué; completar la relación persistente entre criterios, checks y evidencias; y aportar mediciones comparables de calidad, seguridad y efectividad. La configuración de modelos no expresa por sí misma la profundidad de ejecución. Un resultado declarado tampoco demuestra que se hayan inventariado todos los criterios del issue o verificado el comportamiento afectado.

Hay capacidades pendientes que ya tienen issues: criterios y trazabilidad [#147][i147]/[#290][i290], integración behavioral [#156][i156]–[#159][i159], baseline del comportamiento afectado [#251][i251], garantías de seguridad [#259][i259]/[#294][i294] y cierre verificable [#261][i261]. Completarlas tiene prioridad sobre añadir agentes, subsistemas o controles redundantes. No se añade backlog por la mera existencia de ideas similares en otra herramienta.

## 2. Visión y objetivos

Queremos una plataforma profesional de ingeniería con agentes que sea configurable, segura, medible, reproducible, mantenible y eficiente. Debe conservar la portabilidad entre Claude Code, Codex y las superficies soportadas; la ampliación a OpenCode se valida en [#219][i219], sin dar por aprobadas sus decisiones pendientes. Orca conserva su responsabilidad de ejecución supervisada.

El éxito se mide mediante resultados verificados, calidad del cambio, estabilidad, riesgo y coste. Más código generado, más llamadas de revisión o más scanners no son indicadores suficientes de mejora. Los modos deben permitir distinta profundidad sin rebajar obligaciones aplicables, ocultar incertidumbre ni trasladar costes innecesarios al usuario.

M1–M4 delimitan el candidato principal de CCT 2.0. M5 depende de datos reales de producción y no bloquea ese candidato. M6 es optimización posterior. La confianza de tests mediante mutation [#332][i332] también puede quedar fuera de la entrega inicial si no demuestra valor adicional.

## 3. Principios y prioridades

- **Reutilización antes que creación.** Ampliar skills, contratos, runtime y persistencia existentes. Una nueva responsabilidad lógica no implica otro servicio, agente o etapa.
- **Simplicidad.** Entregas pequeñas o medianas con resultados verificables; evitar abstracciones para necesidades hipotéticas y refactorizaciones generales como prerrequisitos artificiales.
- **Evidencias antes que afirmaciones.** Separar código presente, conexión funcional, tests superados, comportamiento observado y cumplimiento de un criterio. La ausencia de evidencia no prueba automáticamente un defecto.
- **Seguridad y aislamiento.** Conservar permisos por etapa, protección de credenciales, workspaces y revisión humana. Un perfil u override no puede retirar controles obligatorios.
- **Compatibilidad hacia atrás.** Mantener contratos de findings, reviews y verificación; evolucionar esquemas y configuración de forma explícita. Las instalaciones existentes deben seguir teniendo un comportamiento compatible.
- **Calidad incremental.** Comparar base y HEAD; distinguir deuda preexistente y regresiones. No convertir el cambio en una campaña de saneamiento de todo el legacy.
- **Controles proporcionales al riesgo.** Activación determinista cuando sea posible, resultados inconclusos explícitos y herramientas opcionales sin imposición universal.
- **Separación de configuración.** Perfil de ejecución, perfil de modelos y políticas de seguridad tienen responsabilidades distintas. Las etapas se configuran por proyecto y pueden recibir overrides de invocación compatibles.
- **Medición objetiva de efectividad.** Reutilizar telemetría y estadísticas, conservar denominadores, procedencia e incertidumbre, y comparar cohortes de trabajo y riesgo.
- **Independencia de proveedores.** Mantener los proveedores soportados y evitar dependencias propietarias obligatorias o un segundo orquestador divergente.
- **Coste y latencia.** Reducir trabajo redundante sin sacrificar corrección, trazabilidad ni obligaciones. No crear otro reviewer por cada métrica.

## 4. Filosofía sobre skills y herramientas externas

Uncle Bob, SonarSource, Aikido, Snyk y otras fuentes aportan inspiración técnica o integraciones opcionales. No se importan colecciones completas de skills, arquitecturas ni sistemas de gobernanza. Los principios generales de ingeniería se aprovechan mediante las capacidades habituales de los agentes y las revisiones existentes.

Las mediciones objetivas deben proceder de analizadores reproducibles. Las referencias externas pueden mejorar la consistencia de una review, pero no justifican nuevas etapas por sí mismas. Una eventual reutilización de contenido exigiría revisar su licencia; la planificación no autoriza copiarlo. La selección de herramientas debe responder a una carencia demostrada y evitar solapamientos.

## 5. Modos de ejecución

Los cinco modos comparten contratos y planificación. No crean cinco implementaciones del ciclo.

| Modo | Objetivo y límite |
|---|---|
| **Prototype** | Experimentación rápida y salida local, reutilizando `local_only`. No denominar esa salida `READY_FOR_MANUAL_MERGE`. Publicar o pedir aprobación activa las garantías correspondientes. |
| **Standard** | Desarrollo habitual con equilibrio entre profundidad, seguridad, calidad, coste y latencia. |
| **Full** | Todos los controles aplicables y declarados, con mayor profundidad. No significa instalar todas las herramientas del roadmap ni repetir revisiones sin cambios. |
| **Hotfix** | Reproducción del defecto, cambio mínimo y regresión focalizada. No concede una excepción general a seguridad o revisión. |
| **Custom** | Base segura con configuración explícita de etapas. Los overrides no convierten controles omitidos en aprobados ni eliminan obligaciones. |

### Políticas de etapa

| Política | Semántica prevista |
|---|---|
| `disabled` | No solicitar la etapa. Si contradice una obligación aplicable de seguridad o una dependencia necesaria para el resultado solicitado, el plan es inválido y se explica el conflicto. |
| `auto` | Resolver mediante reglas deterministas y señales disponibles. Riesgo desconocido no equivale a ausencia de riesgo. El plan puede conservar una condición pendiente hasta disponer del diff. |
| `enabled` | Programar cuando resulte aplicable. La indisponibilidad se registra; esta preferencia no crea por sí sola una obligación de éxito. Tampoco permite ignorar defectos confirmados o findings bloqueantes. |
| `required` | Cuando aplica, exigir resultado y evidencia suficientes para completar el objetivo. Una herramienta ausente o un resultado inconcluso no satisface la obligación. |

Las obligaciones son monotónicas: el agente puede solicitar controles adicionales, pero no retirar los requeridos. Los conflictos con overrides se rechazan con procedencia visible; no se ignoran silenciosamente. La precedencia concreta de configuración se entrega en [#328][i328], coordinada con [#285][i285], manteniendo separados modelos, ejecución y seguridad.

### Matriz de activación aprobada

`R`: required; `A`: auto; `E`: enabled; `D`: disabled. Las filas incluyen etapas y controles integrados: **una fila no implica otro agente ni otro dispatch**. Las capacidades futuras se habilitan conforme se implementen, no por publicar esta matriz.

| Etapa o control | Prototype | Standard | Full | Hotfix | Custom |
|---|---|---|---|---|---|
| Preflight, permisos, identidad y trazabilidad | R | R | R | R | R |
| Issue readiness | A | A | R | A | Configurable |
| Implementación | R | R | R | R | Configurable |
| Verificación esencial del proyecto | R | R | R | R | R para producir cambio verificado |
| Revisión independiente | D, salida local | R | R | R | Condicionada al objetivo |
| Auditoría de seguridad | A | A | R cuando aplica | A | Nunca por debajo de obligaciones |
| Métricas de calidad | A, ligeras | A, incrementales | E, alcance ampliado | A, cambio focalizado | Configurable |
| Behavioral | A | A | R para flujos aplicables | A, regresión afectada | Configurable |
| Mutation | D | D | A | D | Configurable |
| DAST | D | A | A | A, solo si pertinente | Configurable |
| Resolución de findings | A | A | A | A | Puede detener para intervención |
| Rereview | Condicional; véase regla siguiente | Condicional; véase regla siguiente | Condicional; véase regla siguiente | Condicional; véase regla siguiente | Condicional; véase regla siguiente |
| CI requerida del HEAD | Al publicar | R | R | R | Obligatoria para merge-ready |
| Merge humano | Fuera de salida local | R | R | R | R cuando corresponda |

**Decisión definitiva sobre rereview:** si no hay modificaciones posteriores a la revisión que requieran volver a verificarla, no se ejecuta rereview. Se aplica a Prototype, Standard, Full, Hotfix y Custom. Full no impone una repetición incondicional. Sin correcciones ni cambios que invaliden la evidencia, no se repite la revisión. Los hallazgos abiertos sin correcciones conservan sus bloqueos; no se vuelve a revisar el mismo estado para intentar obtener otro resultado. Ante cambios posteriores, se reevalúan los controles cuya evidencia haya quedado invalidada. Cuando se solicita una nueva aprobación y la revisión anterior ya no es válida, la comprobación correspondiente es obligatoria.

### Dependencias, estados y replanificación

Review necesita un artefacto de implementación y un HEAD identificable. Resolve necesita findings o checks fallidos concretos. Rereview necesita el estado de revisión anterior y cambios relevantes posteriores. La aprobación exige revisión y checks válidos para el mismo HEAD. Los bucles de corrección siguen acotados; no se sustituyen por un DAG ilimitado.

El dry-run inicial es de solo lectura y puede mostrar condiciones pendientes. Tras observar el cambio se genera una revisión del plan; cambiar HEAD o señales relevantes obliga a reconsiderar controles afectados. Reanudar no autoriza a reutilizar evidencia invalidada. [#262][i262] conserva presupuestos a lo largo de replanificaciones y resume.

El contrato distinguirá etapa omitida, bloqueo, error de ejecución, herramienta ausente, cancelación/timeout y resultado inconcluso, separando ejecución de conclusión funcional. Deben mantenerse las distinciones reales entre fallo, no verificado y omitido; no convertir `UNVERIFIED` o `SKIPPED` en éxito. Los nombres definitivos y la compatibilidad del sobre de resultados se resuelven en [#327][i327]/[#290][i290], sin redefinir unilateralmente los contratos actuales.

## 6. Calidad, arquitectura y ciberseguridad

### Calidad incremental y evidencia fiable

[#331][i331] empieza con **un lenguaje y métricas concretas**, utilizando analizadores existentes siempre que sea posible. Compara base y HEAD con versiones, configuración, alcance y procedencia identificables. Debe distinguir deuda preexistente, cambios de medición y regresiones. Los resultados se entregan a las reviews existentes; no se crea otro agente de review ni un analizador universal propio.

| Evidencia | Utilidad | Límite de interpretación |
|---|---|---|
| Complejidad ciclomática | Número de caminos de control; orienta pruebas y revisión de funciones modificadas. | No prueba responsabilidades múltiples ni un defecto funcional. Depende de las convenciones del analizador. |
| Complejidad cognitiva, anidamiento y tamaño | Señalan dificultad de lectura o concentración de lógica; [#191][i191] ofrece una señal sencilla de tamaño. | No son medidas universales ni justifican un bloqueo por sí solas. |
| Duplicación | Identifica fragmentos repetidos y su evolución. | Similitud textual no demuestra duplicación de conocimiento; fixtures y código generado requieren contexto. |
| Acoplamiento, dependencias y ciclos | Evidencian relaciones observables entre módulos; una regla de capas declarada puede comprobarse. | Muchos imports no prueban mal diseño. Un ciclo solo bloquea cuando incumple una regla pertinente y verificable. |
| Cohesión y responsabilidades | Convergencia de señales: dependencias dispares, estados afectados, reglas de dominio y razones de cambio. | SRP, SOLID y cohesión arquitectónica necesitan interpretación; no reciben puntuaciones arbitrarias. |
| Hotspots y deuda | Combinar complejidad con churn y datos fiables de defectos ayuda a priorizar. | Churn no equivale a defectos. No inventar deuda en horas ni ROI a partir de una métrica aislada. |
| Cobertura y mutation acotada | Evidencia adicional sobre tests del cambio, mediante [#332][i332]. | Cobertura no demuestra calidad de aserciones; mutantes equivalentes, entorno y coste limitan la conclusión. |

**Una función con demasiadas responsabilidades no se detecta de manera fiable mediante un único umbral.** Una herramienta puede reproducir su complejidad, dependencias o relaciones de datos; el juicio requiere explicar qué responsabilidades independientes reúne y qué problema concreto produce. Por ejemplo, coordinar persistencia, reglas de negocio y publicación puede ser una orquestación legítima. La review debe examinar el contexto antes de pedir una separación.

Una señal reproducible puede justificar información o una advertencia sobre el cambio. Para elevarla a finding se necesita un argumento contextual verificable: regla arquitectónica acordada incumplida, defecto, riesgo concreto o regresión demostrable. Un bloqueo exige la obligación o severidad aplicable y evidencia suficiente. Longitud, LCOM, número de mocks, un score de mantenibilidad o deuda legacy no justifican automáticamente bloquear. Los umbrales iniciales se calibran con la base del proyecto, sin convertirlos en estándares universales.

[#260][i260] aporta señales sobre verificaciones debilitadas. [#251][i251] conserva el baseline del comportamiento afectado; [#237][i237] selecciona tests sin retirar obligaciones de [#290][i290]. Los metadatos comunes de [#146][i146] son reutilizables sin imponer screenshots o visualización a proyectos backend. La integración behavioral se completa en [#156][i156]–[#159][i159] antes de inventar una verificación paralela.

### Seguridad proporcional y trazable

Primero se consolidan las garantías actuales mediante [#259][i259], [#261][i261] y [#294][i294]. Esta última mantiene prioridad alta y debe preceder a ampliaciones sensibles de aislamiento y credenciales; no bloquea contratos o planificación sin dispatch. Se conservan las decisiones del propietario sobre L1/L2, opt-out explícito por proyecto, validación por sistema operativo y la separación del publisher. Las decisiones H-03/H-05 siguen pendientes en su issue.

Después, [#333][i333] normaliza observaciones y [#334][i334] introduce un piloto de checks declarados según riesgo. SAST, SCA, secretos, contenedores, IaC, SBOM y DAST/API se seleccionan cuando el cambio y el entorno lo justifiquen. No se integran simultáneamente herramientas equivalentes ni se hacen obligatorios todos los scanners. [#291][i291] solo es prerrequisito de la ruta host que lo necesite.

Una observación de scanner no es una vulnerabilidad confirmada. Deben conservarse procedencia, versión, localización, fingerprint, contexto de ejecución y relación base/HEAD para distinguir nueva exposición y hallazgos preexistentes. La review conserva el triage, la justificación del riesgo y el contrato de findings/rereview; las correcciones se verifican con evidencia reproducible. La severidad del proveedor por sí sola no determina un gate. Tampoco se interpreta un scanner ausente como aprobado.

Los controles de ejecución siguen tratando el código, entradas de agentes y dependencias como superficies de confianza distintas. Ninguna integración justifica ampliar permisos, exponer credenciales o sustituir el aislamiento existente sin demostrar su necesidad y respetar [#294][i294].

## 7. Métricas de ciclos y DORA

[#127][i127] amplía mecanismos existentes de telemetría, historial, journal y estadísticas. Se buscan tiempos totales y por etapa, coste por ciclo/cambio verificado, éxito al primer intento, reintentos, rework, findings confirmados frente a falsos positivos, efectividad de review/rereview, intervenciones humanas, defectos escapados cuando sean atribuibles y sobrecoste de verificación.

Las comparaciones deben usar categorías de trabajo, riesgo, modo, proveedor y modelo con cobertura de datos visible. No se generan rankings simplistas de modelos o desarrolladores. Un resultado desconocido no es cero; distinguir costes observados, estimados y ausentes, junto con su base de precios. [#185][i185], [#192][i192] y [#180][i180] mejoran identidad y atribución. El reporting histórico observacional no depende de [#126][i126]; las afirmaciones controladas sí necesitan su diseño experimental.

**Reserva desde el primer contrato:** el ExecutionPlan conserva perfil de ejecución utilizado, versión del contrato, identidad y revisión del plan, procedencia de decisiones, configuración efectiva y motivos de activación y omisión. Así se habilita el análisis posterior por modo de [#127][i127] sin implementar esas métricas en la fase de contratos.

### DORA requiere hechos de producción

| Métrica | Datos necesarios; límite frente a Git/PR |
|---|---|
| Change lead time | Relación atribuible entre cambios y su despliegue satisfactorio en producción. El tiempo de issue o PR no la sustituye. |
| Deployment frequency | Eventos de despliegue satisfactorio en producción, servicio y ventana definidos. Merge o release no son prueba suficiente. |
| Failed deployment recovery time | Despliegue fallido, inicio y restauración verificables y relacionados. Tiempo de resolución de comentarios no es recuperación. |
| Change fail rate | Despliegues fallidos y denominador de despliegues de producción según una semántica acordada. Findings de review no son fallos de producción. |
| Deployment rework rate | Despliegues atribuibles a rework correctivo de producción y denominador explícito. Iteraciones del agente no son ese rework. |

[#335][i335] incorpora importadores explícitos para GitHub Deployments y JSON neutral versionado de incidentes, sin otro servicio; el mapeo explícito de entornos a servicios evita inferir producción. Estas son las opciones por defecto implementadas; la selección de fuente real y la semántica de servicio/producción siguen pendientes de confirmación del responsable contra eventos reales. La aceptación de #335 sigue condicionada a validar los importadores con eventos reales anonimizados y una configuración comprobable; las pruebas sintéticas no satisfacen esa evidencia. [#336][i336] calcula las cinco métricas con cobertura y limitaciones explícitas, preservando identidad externa y relaciones atribuibles sin forzar un PR a equivaler a un despliegue.

El informe DORA *The ROI of AI-assisted Software Development*, edición 2026.1, se utilizó en la auditoría como referencia sobre baseline, aprendizaje, adaptación del pipeline y coste de verificación. No autoriza estimaciones numéricas de ROI sin datos propios. Aumentar velocidad local puede aumentar el trabajo posterior; por eso se miden resultados, estabilidad, calidad y coste conjuntamente.

## 8. Arquitectura de evolución

Se conserva el driver y el bucle existentes, las skills, los contratos de findings y verificación, la gestión de workspaces/permisos, la supervisión de Orca y la persistencia actual. Cuatro responsabilidades lógicas organizan la extensión:

| Responsabilidad | Límite previsto |
|---|---|
| **Stage Registry** — [#327][i327] | Metadatos estáticos y validados de etapa, skill, rol, workspace, contrato y dependencias. No es una plataforma dinámica de plugins. |
| **Execution Profile Resolver** — [#328][i328] | Resuelve modos, capas y overrides, conservando procedencia. No selecciona modelos ni redefine políticas de seguridad. |
| **Dependency Planner** — [#328][i328]/[#329][i329] | Construye el plan inspeccionable y sus condiciones; revisa el plan al disponer de nuevas señales. Mantiene el bucle de corrección existente. |
| **Policy Engine** — [#328][i328]/[#329][i329] | Evalúa reglas y obligaciones con funciones deterministas; reutiliza seguridad, boundary y CI. No ejecuta comandos ni permite rebajar obligaciones. |

Son responsabilidades, **no cuatro servicios o paquetes obligatorios**. El plan compartido alimenta el runtime nativo y [#330][i330] lo adapta al recorrido supervisado de Orca. Orca conserva Run/Task y las identidades de `OrcaDispatchContext`; un receipt de lanzamiento no equivale al resultado de la tarea.

```mermaid
flowchart LR
    C[Configuración y overrides] --> R[Resolver de ejecución]
    S[Stage Registry] --> R
    R --> P[Plan y dependencias]
    G[Políticas y señales] --> P
    P --> D[Driver existente / supervisión Orca]
    D --> E[Ejecutor soportado]
    E --> V[Resultados y evidencias]
    V --> G
    V --> T[Telemetry, journal y stats]
```

### Contratos previstos y compatibilidad

- **ExecutionPlan:** contrato versionado, identidad/revisión, objetivo, perfil, configuración efectiva y huellas, políticas, base/HEAD, etapas, obligación, condición, dependencias, motivos y procedencia. Reserva desde el inicio el contexto de análisis por modo.
- **StageResult:** conserva el resultado funcional actual y añade un sobre de ejecución compatible. Separar ejecución, conclusión y findings; no perder estados no verificados.
- **CheckResult:** se alinea con [#290][i290]: identidad, comando, contexto, commit, resultado y evidencia. La selección de tests no puede eliminar una obligación registrada.
- **AnalysisObservation:** medición o candidato de scanner con origen, versión, fingerprint y comparación. Su existencia no lo convierte automáticamente en finding.

Los detalles se cierran en las issues responsables. [#290][i290] conserva pendiente la decisión sobre cuándo CI puede satisfacer una verificación local no ejecutada. [#219][i219] conserva D-001–D-003 pendientes. Esta estrategia no decide esas cuestiones por anticipado.

La migración parte de defaults compatibles, sin exigir herramientas opcionales para la base. Las skills y la configuración instalada no deben quedar divergentes del runtime; [#257][i257] acompaña cada entrega afectada. [#189][i189] permite una extracción acotada y neutral del bucle. Las refactorizaciones [#187][i187]/[#188][i188]/[#190][i190] son precedencias de integración según los archivos modificados, no una reescritura previa obligatoria.

## 9. Roadmap, dependencias y milestones

### Épica e issues nuevas

[#326][i326] coordina exclusivamente las cuatro entregas de modos [#327][i327]–[#330][i330]; no añade implementación propia. Las otras siete issues tienen resultados independientes y se relacionan por contratos y evidencia.

| Issue | Título aprobado | Prioridad |
|---|---|---|
| [#326][i326] | Deliver shared execution profiles across native and Orca cycles | P0, épica |
| [#327][i327] | Define a static stage registry and versioned execution-plan contracts | P0 |
| [#328][i328] | Resolve execution profiles, dependencies and a read-only dry-run plan | P0 |
| [#329][i329] | Execute and replan native cycles under mandatory policy gates | P0 |
| [#330][i330] | Use the shared execution plan in supervised Orca cycles | P0 |
| [#331][i331] | Produce comparable incremental code-quality evidence for existing reviews | P1 |
| [#332][i332] | Assess changed-test confidence with coverage and bounded mutation evidence | P1, opcional |
| [#333][i333] | Normalize incremental security observations into review evidence | P1 |
| [#334][i334] | Run declared security checks proportionally to change risk | P1 |
| [#335][i335] | Import attributable production deployment and incident events | P2, condicionada |
| [#336][i336] | Report the five DORA metrics with explicit data coverage | P2, condicionada |

### Dependencias estrictas

- Camino habilitante: **[#327][i327] → [#328][i328] → [#329][i329] → [#330][i330]**.
- [#259][i259], [#261][i261] y [#290][i290] bloquean la integración completa de [#329][i329]. Se desarrollan en paralelo al planner.
- [#146][i146] + [#156][i156] → [#157][i157] → [#158][i158]. [#146][i146] + el núcleo [#155][i155], ya completado al planificar, → [#159][i159]. #159 no tiene que esperar a #158.
- [#290][i290] + los metadatos comunes de [#146][i146] → [#331][i331], [#332][i332] y [#333][i333]. Esto no exige hacer obligatoria la captura visual de #146.
- [#333][i333] + [#294][i294] → [#334][i334]. [#294][i294] + [#290][i290] → [#291][i291].
- [#335][i335] → [#336][i336]. Los adaptadores y la semántica de servicio/entorno están implementados con opciones por defecto, pendientes de confirmación contra eventos reales; antes de completar #335 y empezar #336 debe verificarse al menos una integración con eventos reales anonimizados.
- [#185][i185] → [#186][i186] mientras esa extracción conserve el alcance que usa la identidad común.

### Precedencias recomendadas, condiciones y trabajo paralelo

[#147][i147] es independiente de los modos; puede adelantarse o desarrollarse en paralelo con #290 para alinear criterios. **No bloquea #327 ni #328.** [#294][i294] es prioritaria antes de nuevas superficies sensibles de ejecución, **no bloquea #327/#328 sin dispatch**.

[#189][i189] es recomendable antes de integrar #329, sin dependencia estricta. No se exige completar toda la cadena de refactorización #186–#190. #187 ayuda antes de cambios extensos en `CycleRecorder.stage`; #188 antes de migraciones simultáneas; #190 se coordina con #219 según los archivos afectados. Se preserva la decisión histórica del propietario sobre rollback transaccional del worktree en #189.

[#260][i260] es recomendable antes de ampliar test intelligence/scanners. [#262][i262] debe acotar consumo antes de activar mutation automáticamente o campañas costosas; no bloquea importar evidencias ya producidas. [#185][i185]/[#192][i192] son precedencias de integración para agregaciones complejas. #127 necesita el contexto de planes para comparar modos, sin convertir todas las mejoras de identidad en bloqueos generales.

[#291][i291] solo bloquea la ruta host de #334. La fase **#238-A** conserva capacidades de proveedores y puede adelantarse. La fase **#238-B**, publicación desde runtime, conserva la decisión L-5 del propietario: después de [#288][i288]/[#290][i290]/[#291][i291]/[#293][i293]/[#294][i294]; #288 y #293 ya estaban completadas al planificar. No se aplica esa dependencia a toda #238. Solo si se aprueba D-003 de #219 con publicación desde runtime se convierte esa relación condicionada en una dependencia de su entrega.

### Grafo principal

Flechas continuas: bloqueos del alcance indicado. Flechas discontinuas: recomendaciones o condiciones explícitas. El nodo #238-B representa **una fase**, no un bloqueo global de #238. La flecha hacia #127 representa la disponibilidad necesaria del plan para el análisis por modo, no un bloqueo del reporting histórico independiente.

```mermaid
flowchart TD
    N327["#327 Registry y contratos"] --> N328["#328 Resolver y dry-run"]
    N328 --> N329["#329 Ejecución nativa"]
    N329 --> N330["#330 Paridad Orca"]
    S259["#259 Triggers de seguridad"] --> N329
    S261["#261 Invariantes de publicación"] --> N329
    V290["#290 Criterios y checks"] --> N329
    R189["#189 Bucle explícito"] -. recomendable .-> N329
    R147["#147 Requirement fit"] -. independiente: alinear criterios .-> V290
    B262["#262 Presupuestos"] -. integrar límites .-> N329

    A146["#146 Metadatos de artefactos"] --> B157["#157 Enforcement behavioral"]
    B156["#156 Configuración y doctor"] --> B157
    B157 --> B158["#158 Fix loop behavioral"]
    A146 --> B159["#159 CI y lector"]
    V290 --> Q331["#331 Calidad incremental"]
    A146 --> Q331
    V290 --> T332["#332 Evidencia de tests"]
    A146 --> T332
    V290 --> S333["#333 Normalización security"]
    A146 --> S333
    S333 --> S334["#334 Checks según riesgo"]
    S294["#294 Credenciales y aislamiento"] --> S334
    S294 --> H291["#291 Runner host"]
    V290 --> H291
    H291 -. solo ruta host .-> S334
    H291 --> P238B["#238-B Publicación runtime"]
    V290 --> P238B
    S294 --> P238B
    P238B -. si D-003 se aprueba .-> O219["#219 OpenCode"]

    N329 --> M127["#127 Métricas por modo"]
    M185["#185 Identidad"] -. recomendable .-> M127
    SRC{"Fuente real de producción"} --> D335["#335 Eventos"]
    D335 --> D336["#336 DORA"]
```

### Secuencia de integración recomendada

El orden no es una cola estrictamente serial ni una estimación de duración. Las dependencias anteriores prevalecen sobre el orden de llegada de los PR. Los criterios completos permanecen en cada issue.

| Orden | Issue / prioridad | Motivo y resultado que habilita | Paralelo |
|---|---|---|---|
| 0 | [#326][i326] / P0 | Seguimiento y aceptación común; sin implementación propia. | Todo |
| 1 | [#294][i294] / P0 | Aislamiento y credenciales para ampliar ejecución con seguridad. | Planner y skills |
| 2 | [#259][i259] / P0 | Triggers reutilizables por políticas obligatorias. | #294 y planner |
| 3 | [#147][i147] / P0 | Criterios escritos y experimentos E1/E2; mejora independiente. | Seguridad y planner |
| 4 | [#327][i327] / P0 | Contrato común sin alterar todavía la ejecución. | Seguridad |
| 5 | [#328][i328] / P0 | Resolver y dry-run de cinco modos, tras #327. | #261 y #290 |
| 6 | [#261][i261] / P0 | Invariantes externas antes de nuevas transiciones. | #290 |
| 7 | [#290][i290] / P0 | Criterios → checks → resultados; resolver sus decisiones pendientes. | #328 |
| 8 | [#189][i189] / P0 recomendada | Extracción neutral y acotada del bucle para reducir riesgo de integración. | Contratos puros |
| 9 | [#329][i329] / P0 | Modos nativos reales, tras #328/#259/#261/#290. | Contratos de artefactos |
| 10 | [#330][i330] / P0 | Paridad de decisiones y contratos con Orca, tras #329. | #262 y #285 |
| 11 | [#262][i262] / P0 | Presupuestos recuperables a través de plan y resume. | #285 |
| 12 | [#285][i285] / P0 | Overrides de invocación con precedencia acordada con #328. | #262 |
| 13 | [#146][i146] / P1 | Metadatos comunes reutilizables; visualización opcional. | #156 y #191 |
| 14 | [#156][i156] / P1 | Configuración y doctor sobre el núcleo #155 existente. | Calidad |
| 15 | [#157][i157] / P1 | Enforcement behavioral, tras #146/#156 y alineado con plan/#290. | #159 |
| 16 | [#158][i158] / P1 | Findings y rerun behavioral dentro del fix loop, tras #157. | #159 |
| 17 | [#159][i159] / P1 | CI, conservación y lector; coordinar #145. | #158 |
| 18 | [#191][i191] / P1 | Warning sencillo de tamaño, sin refactorización general. | Behavioral |
| 19 | [#260][i260] / P1 | Señales de checks debilitados para review. | #331 |
| 20 | [#144][i144], [#183][i183] / P1 | Reconnaissance y aclaraciones independientes. | Calidad |
| 21 | [#251][i251] / P1 | Baseline afectado y E4, sin esperar a #144 o behavioral para backend. | #331 |
| 22 | [#331][i331] / P1 | Evidencias incrementales de calidad, tras #290 y metadatos de #146. | #333 |
| 23 | [#237][i237] / P1 | Selección de tests conservando obligaciones; definiciones en su issue. | Normalización security |
| 24 | [#332][i332] / P1 opcional | Cobertura/mutation acotada; presupuesto antes de automatizar mutation. | Scanners |
| 25 | [#333][i333] / P1 | Observaciones security comparables y trazables. | Runner host |
| 26 | [#291][i291] / P1 | Ruta host con grants ya decididos, tras #294/#290. | #333 |
| 27 | [#334][i334] / P1 | Piloto de checks por riesgo, tras #333/#294 y #291 solo en ruta host. | Proveedores |
| 28 | [#238-A][i238] / P0–P1 | Capacidades reales de proveedores; puede adelantarse desde la primera tanda. | Planner y seguridad |
| 29 | [#238-B][i238] / P1 | Publicación desde runtime siguiendo la secuencia del propietario. | Analytics |
| 30 | [#219][i219] / P1 | OpenCode y plan común, con D-001–D-003 aún pendientes. | Proveedores si no hay conflicto |
| 31 | [#257][i257] / P1 | Coherencia skill/runtime en cada superficie cambiada. | Cada entrega |
| 32 | [#185][i185] / [PR #204](https://github.com/datacas/code-cycle-toolkit/pull/204) / P2 | Integrar identidad común sin duplicar el trabajo abierto al planificar. | Modos y calidad |
| 33 | [#192][i192] / P2 | Referencias cualificadas e identidad para atribuir outcomes. | #180 |
| 34 | [#180][i180] / P2 | Piloto operacional; #172/#174 ya completadas al planificar. | #127 |
| 35 | [#127][i127] / P2 | Efectividad por modo/cohorte; #126 solo para afirmaciones controladas. | Evaluación DORA |
| 36 | [#335][i335] / P2 condicionada | Eventos reales tras implementar GitHub Deployments, JSON neutral de incidentes y el mapeo explícito servicio/entorno. | Analytics local |
| 37 | [#336][i336] / P2 condicionada | Cinco métricas con cobertura explícita, tras #335. | No bloquea el núcleo 2.0 |

### Correcciones intercaladas y deuda independiente

| Trabajo existente | Posición aprobada |
|---|---|
| [#275][i275], [#325][i325] | Validar al principio; corregir antes del piloto de evidencia/Orca afectado si se reproducen. |
| [#284][i284] | Investigar antes de declarar estable la publicación del piloto; coordinar con #261. |
| [#245][i245] | Reproducir recuperación/respuestas sobre el runtime vigente antes de ampliar canales. |
| [#246][i246] | Reproducir antes de añadir verificaciones que generen archivos; no duplicar el mecanismo scratch existente. |
| [#282][i282] | Resolver atribución/colisión antes de usar esas revisiones en métricas de eficacia. |
| [#199][i199] | Entrega independiente temprana de trazabilidad. |
| [#145][i145] + [#231][i231] | Acordar alcance por política y entregar un único retry acotado por SHA/check. Conservar esperas estrictas donde correspondan; coordinar #159. |
| [#226][i226] | Antes de usar monitorización concurrente como evidencia del piloto; no bloquea agregados SQLite independientes. |

La cola de refactorización #186–#190 se integra según necesidad, sin bloqueo general de modos. [#184][i184] llega después de estabilizar cambios de skills #147/#260 y referencias. Las demás issues abiertas conservan su planificación independiente: no todas son necesarias para 2.0 ni quedan obsoletas por no aparecer en el camino principal. No se cierra ni fusiona ninguna automáticamente; #145/#231 se coordinan sin borrar su contexto histórico.

### Milestones y criterios de salida

La asignación de una issue a un milestone expresa el objetivo de planificación, no convierte condiciones ni recomendaciones en bloqueos. No se fijan fechas.

M1 update for #439 and #455: #439 now owns configured-command variant
matching, validated pattern grants and compound shell consent with per-segment
guards (PA-19). #455 is absorbed for implementation and stays open until the
integrated Claude and Codex native parity checks are verified; its earlier
exact-only compound restriction is superseded by #439's approved scope.

| Milestone | Contenido y criterio de salida |
|---|---|
| [M1 — Safe, inspectable execution](https://github.com/datacas/code-cycle-toolkit/milestone/1) | #327–#330, #259/#261/#290/#294, presupuestos #262 y overrides #285; #326 coordina. Runtime fixes found while running #330: #385 (P0, manual checks restore and idempotent resume; blocks #330), #382 (host-attested verification evidence) and #383 (malformed stage questions), #388 (P2, manual-check name grammar and resume-history tests; follow-up to #387) and #389 (P1, quota-aware routing and controlled fallback handoff on resume; blocks resolving REV-001 on #384), #394 (P1, resume pending verification when a stored check has no authorized command binding) #395 (P2, quota recovery commands accept repository-registered models), #402 (P2, Orca Task-spec reader binding and stock-CLI documentation; follow-up to #330), #393 (P0, urgent, resume blocked on frozen check identity; fixed in #404) and #406 (P0, urgent, ask the user instead of blocking on any command outside a stage's command table; builds on #289; implemented in #409), plus the stops reported on 2026-11-04, all urgent: #410 (P1, execution plan receipt rejected without naming the field; refined 2026-12-03: #438/#459 already name the field, remaining scope is the carrying comment's identity, separate stop causes, stop only for the gated attempt's own receipt on resume and docs), #411 (P1, remote-ref inspection of the review workspace without retry), #412 (P1, stage report rejected on schema grounds ends BLOCKED after a push), #413 (P1, another rereview of the same head instead of the CI gate), #414 (P1, required verification a review stage cannot run loops on resume), #415 (P1, `cycle_status.py --line` mixes cycles of other repositories) and #416 (P1, `basedpyright` does not fit the verification limit); #383 and #364 are urgent as well. Follow-ups found while running them: #421 (P1, urgent, a base-branch advance by another actor fails running stages as a publication breach or read-only violation), #425 (P1, urgent, an accepted `not_verified` check ends a rereview as `HUMAN_INTERVENTION` instead of `VERIFICATION_INCOMPLETE`) and #422 (P2, `read_operands` misses file operands behind abbreviated grep long options and combined jq short flags; follow-up to #406) and #428 (P0, urgent, interim guidance for the `credential_reads` remedy when `issue_review` cannot read the gh store; docs, skills and test only; the runtime fix is #397), #397 (P0, urgent, `issue_review` reads private GitHub issue data through a runtime snapshot instead of the gh credential store), #398 (P0, urgent, ask for consent to run an authorized Docker Compose `run` verification command instead of refusing it) and #435 (P1, urgent, a `READY` issue review is rejected when the runtime adds `permission_outcomes` to its result; follow-up to #406), #426 (P2, how a cycle reacts to an external base-branch advance: branch update and revalidation; follow-up to #421), #432 (P2, a remote inspection failure after review masks a changed implementer HEAD or working tree; found in #411) and #433 (P2, a review report with an integer `checks[].attempts` is rejected after a completed approval; follow-up to #412) and #377 (P1, urgent since 2026-12-04 because the configured suite now takes 20-33 minutes, per-project and per-check verification timeouts; moved from M2 because the 10-minute limit stopped two consecutive stages on a passing `basedpyright` run that needs 12 min 25 s, see #416), #446 (P1, bounded re-read that confirms a review or rereview publication before retrying; split from #364), #450 (P0, urgent, core principle of agent capability parity: audit and remove the toolkit's own vetoes of what the agent can run) with its child issues for the vetoes no earlier issue tracked, listed in `docs/capability-parity-audit.md`: #455 (P0, urgent, PA-19 compound shell consent regression coverage and manual native verification; consent delivered by #439, native comparison recorded on 2026-11-23 with no divergence), #456 (P0, urgent, consent for Git, gh and Docker table refusals; implemented in #515), #516 (P1, native `claude -p` and `codex exec` parity checks for the #456 consent conversions; AC-2 of #456; closed with the manual procedure `docs/native-parity-runs.md`, since a cycle stage cannot run both native executors), #457 (P1, PA-25 to PA-29 and PA-31 publication become consent with a risk warning and a record; PA-30 stays a role contract with PA-14; configured-test execution remains #291), #458 (P2, run with a disclosed reduced guarantee when the configuration defeats the hook) and #459 (P1, normalize report and receipt representations instead of rejecting them), and #187 (P1, split `CycleRecorder.stage` into typed helpers; moved from M7 because that one 755-line method makes the `basedpyright` check take more than 10 minutes, target 10 s or less, see #416 and #377) and #438 (P0, urgent, one malformed stage receipt in an accumulating comment hides every receipt next to it and blocks a clean review; receipts are read one by one, related to #409 and #412), and #460 (P2, clear a stale declined-check record on a later allow and disclose consented `$TMPDIR` prefixes; follow-up to #398) and #439 (P0, urgent, a grant covers its variants: pattern (regular expression) grants, reads outside the stage workspace and layer attribution of refusals; follow-up to #406) and #464 (P0, urgent, a finished stage ends `BLOCKED` on refused read-only commands and detached runs cannot answer consent; follow-up to #406 and #450)) and #469 (P1, `plan_projection` raises `AttributeError` on a non-object `evidence` item and a finished stage loses its report) and #470 (P1, urgent, the parallel CI gate ends `CI_UNREADABLE` when the plan has no branch-protection API; fall back to declared or SHA check runs; case of #450) and #477 (P0, urgent, a rereview ends `BLOCKED` on a report missing a frozen check's command and on unidentified checks read as declined; follow-up to #412, #433, #398 and #450) and #475 (P0, urgent, resolve and rereview PR comments republish the whole history and are unreadable; show only the round's delta and collapse the rest) and #480 (P0, urgent, an implement report is rejected when a check's proposed executor differs from the frozen dispatched one, so a passing suite stays `not_verified`; found on #383, raised to P0 after it discarded the full-suite evidence of PR #489; covers executor and profile mismatches in stage reports, the frozen identity stays authoritative and the runtime dispatch is recorded separately, the re-freeze on resume stays in #491); #483 (P0, urgent, a `--grant` answer is applied after the resumed dispatch instead of before it, so a granted check is refused again and a Claude permission-layer denial ends `dispatch_failed` instead of asking), #486 (P1, review recovery fails after an unreadable result or a stage-local permission stop: rereviews of the same head repeat, a grant for a dispatch-unique path never matches again, and a clean review with green CI never reaches the CI gate; refined 2026-11-29: receipt recovery mirrors the manual-rereview gate, inherited MCP tools stay under the user's configuration, simple reads of runtime-identified own artefacts need no consent, and grant preflight stays in scope), #500 (P1, a consent holds in every stage role instead of being asked once per role; a global grant still never reaches review; follow-up to #398, #439 and #493) and #491 (P0, urgent, verification evidence of a head is lost: an unexecuted `unverified` result supersedes an executed `pass`, a resume after an interrupt re-freezes `configured-test` as `runtime/runtime`, and no verification-only path runs pending checks under their frozen identity; found on PR #489, separate from #480) and #508 (P0, urgent, the full suite fails in a no-network Codex sandbox: the `srt` isolation probe raises on socket creation and kills the dispatch, and `HeadMovedTests` needs the real origin; the probe must report `not_verified`, the test must be hermetic, and local sockets need a consent path; capability parity #450), #509 (P0, urgent, sandbox grants beyond `docker_host`: local sockets, writable paths and network need a consent path; capability parity #450), #510 (P0, urgent, a failed precheck or probe reports its real cause and degrades instead of a generic BLOCKED), the parity-veto conversions #455–#459 raised to P0 urgent (compound shell, Git/gh/Docker table refusals, never-grant boundaries, defeated hook, report normalization), #507 (P0, urgent, a Codex stage with `docker_host` cannot build images because `~/.docker` is read-only under `workspace-write` and the probe only runs `docker version`; fix: make Docker's state directory writable under the `docker_host` grant, `BUILDX_CONFIG` in the dispatch TMPDIR only as a fallback for a real limit, and make the probe write; capability parity #450), #493 (P0, urgent, a declared `docker compose run` check whose Compose configuration cannot be resolved, such as a missing Compose file or `env_file`, is refused as a consent question that can never be answered and hides its real cause; it should be recorded `unverified` with that cause; follow-up to #398 and #439). Cinco perfiles resolubles, plan inspeccionable, ejecución nativa/Orca coherente, controles obligatorios no reducibles y resume trazable. #147 es independiente y #189 recomendable. Correcciones operativas asignadas siguen condicionadas a reproducción. Recovery priorities: #503 (P1, urgent, durable scoped checkpoints), #504 (P1, urgent, local resolution and verification separated from retryable publication; depends on #503), and #505 (P1, optional local recovery-commit consolidation; depends on #503/#504). Found running #486 on PR #549: #550 (P0, urgent, Claude's permission layer refuses read-only commands and the stage's own publication in dispatched stages, and a completed stage ends `BLOCKED`; regression of #524/#464) and #551 (P1, `run_cycle.py` stops on ambiguous worktrees even when `--cwd` names one); #561 (P0, urgent, the stage hook asks consent for any quoted read-only `grep`, `git grep` or `gh pr view --jq` because `_simple_read_source` rejects quotes, and `gh run view`, `printenv <VAR>`, `which` and `--version` probes are refused, so unattended cycles stop repeatedly; regression of #524, capability parity #450; also compound `;`/`|` read-only lines; delivered in PR #612, native evidence recorded in PR #613, closed 2026-12-17); #566 (P1, `--grant` rejects the option words the permission question shows, e.g. `repository` for `persistent`, and the error blames the valid `command_` ID). #550 scope refined on 2026-11-30: identify the layer that really refuses each command (hook denials were recorded twice as `claude_permission`), inherited MCP tools keep the #486 host-limit model, and the #503 hook refusals are in scope only so a completed stage never ends `BLOCKED`, keeping the #524 consent boundaries; delivered in PR #555. Follow-ups found in that cycle: #556 (P1, a clean rereview ends `HUMAN_INTERVENTION` when its report's `tests.conclusion` is outside the enum), #557 (P1, the runtime downgrades a confirmed publication to `BLOCKED` when the sandbox preflight record is missing) and #558 (P2, sandbox placeholder dotfiles appear untracked in the worktree while a Claude stage runs). Additional urgent P1 recovery scope: #459 (check-level schema and value diagnostics), #282 (review-run `CCR-*` identifier uniqueness; finding identity across permission-stopped retries moved to #565 on 2026-12-07), #486 (restoring command grants and actionable lookup errors), and #506 (effective CLI CI policy across reviewer instructions and resumes). #522 (P0, urgent, first in the urgent sequence: a `--grant` answer given on resume is lost when the resumed stage stops on another refusal before reaching the granted operation; it is never persisted and the same consent is asked on every resume; follow-up to #483 and #500), #523 (P0, urgent, a writing stage that already pushed its change ends `BLOCKED` or `failed` on a refused read-only command, probe or report write, and the cycle stops after the work is done; reconcile the outcome with the code host head; extends the #364/#464 reconciliation to `failed` endings, `$TMPDIR`-only probes and writes, and the runtime's own publication verification), #524 (P0, urgent, stages are refused ordinary read-only Git, gh and unittest commands that the agent runs directly; capability parity #450 and follow-up to #464) and #525 (P1, urgent, quota exhaustion in a writing stage stops the cycle with `dirty_workspace` or `workspace_changed` instead of handing the worktree to the fallback; follow-up to #389; absorbed by #503 on 2026-11-29 and closed by its pull request), all found running #457. #528 (P0, urgent, a clean `rereview` under the `parallel` CI policy stops `BLOCKED` with "another stage published after it" because the receipts an accumulating comment repeats after its own are read as newer publications; found running #522 on PR #527, related to #438). #532 (P1, urgent, a `not_verified` decision offers `outside`, which is never available, so a check that passed cannot be recorded as verified; offer only honourable answers and let the runtime run the configured check with consent; capability parity #450, found running #523 on PR #531) #543 (P0, urgent, a clean rereview after a head move stops `verification_unverified` with no answerable question because the stale `not_verified` conclusion from the head move is never recomputed from the new head's passing checks; found running #459 on PR #542, related to #425 and #486). Found running #524 on PR #533 (2026-11-26): #534 (P0, urgent, a `resolve` stage that pushed its verified fix is reported `BLOCKED` because a refused read left its publication preflight unconfirmed; follow-up to #523), #535 (P1, resuming after a verification answer re-runs a full `rereview` of an unchanged clean head instead of going to the CI gate; related to #486), #536 (P1, a resume grant answered for one executor has no scope when the fallback runs the other; related to #522), #537 (P1, accepted `not_verified` decisions are bound to one head and asked again on every new head; related to #425) and #538 (P2, `max_iterations` defaults to 3 in the CLI while the skills document 6). #563 (P0, urgent, found reviewing #503 after #550): review stages are asked for consent to read the cycle's own evidence diff, and the grant is bound to the per-dispatch path so it never matches a relaunch; overlaps #561 and #275; re-scoped 2026-12-18 by owner decision: reproduce the four forms on `main` and fix only what still fails, exemptions limited to the exact runtime-declared evidence files, and consent keys normalize only the random `diff-<x>` component of those files (same repository, role, operation and logical file) with `cycle`, `persistent` and `forever` scopes; delivered in PR #621, closed 2026-12-18. #622 (P1, urgent, found running #563 on PR #621): stable verification keys across reviews, named condition changes and direct CI gating after an answer on an unchanged clean review. Related to #486, #535, #537 and #582. #565 (P0, urgent, same cycle): reviews interrupted by those stops still publish complete review comments and restart finding IDs at `REV-001`, so resolve stops on an ID clash; owner decisions recorded in the issue on 2026-12-18: the runtime assigns, validates and persists finding IDs and publishes the final review comment, legacy clashing history is reconciled idempotently, and interrupted runs never count as completed reviews; delivered in PR #625. #568 (P1, urgent, found running #504 on PR #567): a `resolve` stage that pushed its fix is handed a 63-character execution-plan digest, fails staged-comment validation and asks the user for the correct digest, which no person can supply. Delivered in PR #653 with validation before dispatch and a dedicated contract stop. Found running #410 on PR #574 (2026-12-04): #577 (P0, urgent, recover complete clean reviews and rereviews after optional read refusals, with explicit or inferred verdicts and a named permission stop for required operations; follow-up to #464/#523, related to #563 and #561) and #578 (P1, a stage report is discarded whole when one check has `level: "review"`, so a passing suite stays `not_verified`; follow-up to #459). #575 (P0, urgent, reported from an external cycle on 2026-12-04): a declared `docker compose run` check can never be granted in review, because `config_sha256` hashes the effective configuration with the clone path and the directory-derived project name, so every review dispatch asks again; normalize the configuration against the checkout; follows #398, #439 and #493, related to #563; delivered in PR #651. Found running #377 on PR #580 (2026-12-04): #581 (P1, a project verification timeout below 600 s caps every Bash call of a Claude stage; REV-001 of PR #580, left open by owner decision), #582 (P1, urgent, a verification answer of `outside` is refused even when the suite passed on the exact SHA, so only `accept` proceeds; #605 made `outside` run the frozen check, and the pull request that closes the issue records that run in the stored plan and final report), #583 (P1, `--from resolve` is ignored when a clean review leaves non-blocking findings open) and #584 (P0, urgent, read-only commands and `$TMPDIR` writes are refused again in implement and review stages; case of #450, related to #550). Reported from an external cycle on 2026-12-04: #586 (P0, urgent, resolve scopes itself to contested IDs, reopens findings the rereview resolved and ignores a new blocking finding, so it loops without progress), #587 (P1, resume refuses a dirty tree caused by a file the cycle's own stage created), #588 (P1, killing a detached stage is recorded as `failed` instead of `interrupted`), #589 (P1, implemented in its pull request: `code_cycle.worktree.setup` declares ordered file copies and commands that the runtime runs once per created worktree or disposable clone, in implement, resolve, review, rereview and verify, so a missing `.env` no longer stops implement or leaves a Docker-based `configured-test` unable to start in review; local files reach review clones only by an opt-in trusted from the base branch, commands ask consent for their exact text, a copied file is never pushed, and a missing Compose `env_file` with a tracked template is proposed once; includes duplicate #594; follow-ups #674, #606, #666 and #675 stay open), #590 (P1, review stages cannot run the declared reproduction commands; case of #450, related to #561 and #440) and #591 (P0, urgent, transfer frozen checks to the fallback executor and ask for every pending verification key in one stop; related to #536, #535, #532 and #582) and #597 (P2, `ci_gate.py` exits with a usage error when `.code-cycle.yml` has an invalid key unrelated to CI; REV-003 of #596, follow-up to #470). Found running #532 on PR #605 (2026-12-10): #606 (P2, the consented `outside` verification runs in a clean clone and misses ignored prerequisites such as `node_modules` or `.env`, so it records a false `fail`; REV-001 of PR #605, related to #589). Found running #543 on PR #609 (2026-12-15): #610 (P1, a detached cycle that dies with the host, such as on sleep or shutdown, stays `running` in `cycle_status.py` with no `interrupted` record and no resume hint; related to #588, #579 and #503). Found running #584 on PR #617 (2026-12-17): #618 (P1, resuming `resolve` with nothing new to push ends `BLOCKED` as "upload unconfirmed"; related to #364, #534 and #557) and #619 (P1, a `persistent` sandbox network grant is downgraded to this run only because the definition question showed no scope; case of #450, related to #522, #536 and #566) and #620 (P1, a resolver that republishes a finding with a reworded title makes the review history unreadable, so a clean change request cannot close; related to #565). Found running #565 on PR #625 (2026-12-19): #626 (P0, urgent, stage agents ignore the configured verification timeout, so implement, resolve and rereview end `BLOCKED` on a 20-40 minute suite; related to #377, #581 and #291), #627 (P1, a stage may return `BLOCKED` with no concrete cause and the runtime accepts it), #628 (P2, `--continue` on a worktree with no implementation only reports the empty state), #629 (P1, urgent, review stages are asked consent to read their own background-task output under a per-dispatch temporary path; related to #486, #563 and #577), #630 (P1, read-only grep with a shell glob or a backtick in its quoted pattern is refused; related to #561 and #431) and #631 (P1, urgent, a completed `CHANGES_REQUESTED` review stops as `no_progress` when an optional read was refused; the review-side case of #577). Found running #635 on PR #636 (2026-12-20): #637 (P1, urgent, a rereview with findings ends `BLOCKED` as "invalid or duplicate review finding" and its findings are neither published nor kept locally; related to #565, #620 and #486; canonical IDs delivered by #668 in #676, regression tests closed with #677). Found running #634 on PR #643 (2026-12-20): #644 (P0, urgent, an accepted verification answer is never applied: telemetry rejects the runtime's own `runtime` profile, the decision key changes between resumes because it hashes journal-restored bindings and consent timestamps, a retry of a runtime-owned check is routed to a profile that does not exist, and `--continue` crashes reusing a stored plan revision; overlaps #622). Reported from a downstream run (2026-12-29): #664 (P1, urgent, a stage refused several mandatory checks stops once with one permission request and `--grant` answer per check, every id a stop or journal decision shows resumes from its recorded definition before dispatch, a refusal on the rerun leaves a request or reports an applied answer, and each command request shows its pattern and risk; capability parity #450, related to #441, #486, #566 and #591). Found running #664 on PR #667 (2026-12-29): #668 (P1, urgent, assign canonical IDs to unique temporary review and rereview findings and retain rejected reviews with field diagnostics, also addressing #637). Found in the rereview of #676: #677 (P2, the refused-read recovery rejects a clean rereview whose new temporary ID repeats a verified prior ID; follow-up of #668, fixed together with #637). Found merging the first external contribution, PR #656 (2026-12-30): #669 (P2, contributor expectations, a maintainer review procedure and a pull request template for external contributions) and #670 (P2, run the release job on a GitHub-hosted runner with isolated Python). |
| [M2 — Evidence-based quality and verification](https://github.com/datacas/code-cycle-toolkit/milestone/2) | #146, #156–#159, #191, #260, #251, #331, #367 (condicionada a #329) y #237 refinada; verificación escalable a suites largas #376–#379 (#376 evalúa primero; #380, límite de concurrencia, condicionada a medición); apoyo de #144/#183, CI #145/#231 y trazabilidad #199. Reviews consumen evidencia comparable, behavioral funciona dentro del ciclo y legacy/desconocidos conservan su estado. #332 es opcional. #544 (P2, a configured `test` check that executes zero tests is recorded as `pass`; found on PR #542). #615 (P1, allow a trailing paragraph when a blank line separates it from the criteria and keep `needs_refinement` for prose between items and nested lists; found running #584 on 2026-12-17). #642 (P2, `test_consent_variants` takes 490 s on the Linux CI runner versus 47 s locally and sets the length of the Linux job; follow-up to #635, PR #636). #639 (P1, record before/after regression-test evidence for a defect fix in the `cc-implement-issue` and `cc-verify` contracts; a missing or infeasible evidence is recorded for the reviewer, never an automatic block; related to #290 and #332 without depending on #332). #640 (P2, bounded pilot of property-based and stateful tests with Hypothesis on the toolkit runtime: #570, finding identity and evidence validity per HEAD; example budget coordinated with #237; wider adoption decided from measured results; TLA+ discarded for now). #399 (P0, urgent, a cycle that local verification caps reports the exact-SHA CI state and the local verification conclusion separately; delivered with its pull request; related to #231, #145, #382 and #378). |
| [M3 — Supported execution surfaces and DevSecOps pilot](https://github.com/datacas/code-cycle-toolkit/milestone/3) | #219, #238-A y #238-B según su secuencia; #333/#334, #291 donde haga falta y #257; #246/#282 condicionadas. Matriz de ejecutores/proveedores declarada y validada, y piloto security sin nuevas vías de privilegio. |
| [M4 — Measured cycle effectiveness](https://github.com/datacas/code-cycle-toolkit/milestone/4) | #185, #192, #180 y #127 (primera entrega: observabilidad descriptiva de revisiones). Tiempos, costes, rework, findings e intervenciones por cohortes con cobertura de datos visible. [#391](https://github.com/datacas/code-cycle-toolkit/issues/391), P2: benchmark offline de reviewers, A/B informativo por caso con etiquetas independientes; entrega experimental independiente, sin bloquear el candidato principal ni depender de #126/#331/#335. [#570](https://github.com/datacas/code-cycle-toolkit/issues/570), P2: order stats by recording sequence, not wall-clock time, so a backward clock step cannot turn a first review that requested changes into a first-pass approval. |
| [M5 — Production delivery analytics](https://github.com/datacas/code-cycle-toolkit/milestone/5) | #335/#336. Cinco métricas DORA sobre eventos reales y atribuibles; ninguna sustituida por métricas de PR. Condicionado a datos de producción; opcional para el candidato principal. |
| [M6 — Evidence-led optimization](https://github.com/datacas/code-cycle-toolkit/milestone/6) | #126/#128 y únicamente otras iniciativas P3 seleccionadas deliberadamente. Mejoras con evidencia suficiente y sin degradar garantías. Evolución posterior. |
| [M7 — Runtime hardening and UX](https://github.com/datacas/code-cycle-toolkit/milestone/7) | F0 follow-ups #197/#198/#201, the F1/F2 refactor queue (#181, #184, #186, #188, #190) and cycle UX (#202, #225, #263, #264, #265, #267, #300, #321, #323), plus #431 (P2, `git ls-tree` and quoted glob pathspecs in read-only stage Git commands; related to #197) and #434 (P2, name the offending line and propose a rewrite when the acceptance-criteria gate stops a work item) and #495 (P2, skip the Windows jobs on the fast path so a docs-only pull request does not queue for a Windows runner) and its follow-up #632 (P2, run the mapped documentation tests of a docs-only change once on Linux instead of on the four Windows shards) and #633 (P0, stop re-running the full validation on `main` after merging an up-to-date pull request; the ruleset already requires validated, up-to-date pull requests, so the `push` run only delays other checks and spends runner time; delivered in PR #647, closed 2026-12-21) and #634 (P0, urgent, update the roadmap in the pull request that works on or closes the issue instead of a separate roadmap pull request; this table and the per-issue lists stay as they are, and `cc-implement-issue` updates the issue's entries in every section that lists it; delivered in its own pull request) and #540 (P2, constrain stage results with the executors' JSON Schema output flags, `claude -p --json-schema` and `codex exec --output-schema`, keeping local validation mandatory; follow-up to #459). #579 (P2, the detached cycle log stays empty until the cycle ends; found running #410). #648 (P1, the review stage can end before publishing its receipt, losing a clean review) and #649 (P1, the implement stage writes a placeholder change-request ID and stops a published pull request as `BLOCKED`), both found running #633. Fewer runtime stops and fewer interruptions, integrated as needed. Does not block M1–M4. |
| [M8 — Live monitoring](https://github.com/datacas/code-cycle-toolkit/milestone/8) | #161–#169. Read-only monitoring of cycles and workspaces. After the main candidate M1–M4; #226 lands first. |
| [M9 — Repository knowledge](https://github.com/datacas/code-cycle-toolkit/milestone/9) | #207–#217 and #250. Four-phase discovery and validation of repository knowledge with a measured pilot. After the main candidate M1–M4. |

M6 also holds the model registry and discovery issues #121–#125 and #129, which feed the routing recommendations of #128.

### Priority labels and triage

- Every issue carries one milestone and one label: `P0` (critical path of 2.0), `P1` (needed for 2.0 after it), `P2` (measurement or conditional) or `P3` (deliberate or deferred). The labels mirror the integration sequence above.
- `priority: urgent` is separate from the milestone: it marks a defect that blocks cycles today (at the time of writing #338, #342 and #348, all in M1) and is removed once fixed. A milestone is not used for "critical" because an issue has only one milestone and an urgent fix must keep the one that describes its outcome.
- A new issue without a milestone is untriaged; see "Issue planning" in `AGENTS.md`.

### Urgent parity and recovery sequence (before the next release)

These 22 issues run before the 2.0 integration sequence above. In the project they carry `Order` -22 to -1, so they sort first; #522 (`Order` -22) was added on 2026-11-23 at the top, and #523, #524 and #525 right after it from the friction found running #457 (the owner reordered them the same day). The owner decided on 2026-11-17 to keep all of them P0 or `priority: urgent`, and that **a release is cut when every one of them is closed**.

| Wave | Issues (in order) | Theme |
|---|---|---|
| 0 | #522, #523, #524, #459 | Cycle stops that a person must clear by hand: a `--grant` answer lost on resume (#522), a stage that already published ends `BLOCKED` or `failed` on a refused read-only command or probe (#523), ordinary read-only Git, gh and unittest commands refused to stages (#524, capability parity #450) and a report rejected on its representation, which leaves a passing suite `not_verified` and asks the same verification decision once per check (#459, moved here from wave 3 on 2026-11-23); all P0, urgent |
| 1 | #508, #507, #510 | Sandbox and precheck failures that stop reviews and CI now |
| 2 | #509, #456, #455, #457, #458 | Sandbox grants and conversion of toolkit vetoes to consent (agent capability parity, #450); serial, they share `grants.py` and `stage_permissions.py`. The owner refined #458 on 2026-11-27: managed `allowManagedHooksOnly` and the nested Codex socket limit (#268) stay reported real limits, and every other setting that defeats the hook becomes a separate `reduced_guarantee_consent`, never global for review roles and limited to the cycle when the setting comes from the change under review; PR #545 |
| 3 | #550, #486, #503, #504, #525, #410, #425 | Recovery, resume and final statuses; #503 and #504 share `cycle.py` and `run_cycle.py`; #525 (P1, urgent) hands the worktree to the fallback when quota runs out mid-stage, now delivered inside #503 on its checkpoints |
| 4 | #470, #506, #282, #415 | CI gate policy, review run identity and status feed |

### Primera tanda aprobada

1. **[#294][i294]** — garantías de credenciales y aislamiento; en paralelo con planner/review.
2. **[#259][i259]** — triggers de seguridad que las políticas deben respetar; en paralelo con #294.
3. **[#147][i147]** — criterios escritos y E1/E2; independiente de seguridad y modos.
4. **[#327][i327]** — registro y contrato sin dispatch; no espera a #147/#294.
5. **[#328][i328]** — resolver y dry-run tras #327; en paralelo con #261/#290.
6. **[#261][i261]** — invariantes externas; en paralelo con #290.
7. **[#290][i290]** — obligaciones verificables; en paralelo con #328, preservando sus decisiones pendientes.
8. **[#189][i189]** — extracción neutral recomendable para integración, sin exigir toda F2.
9. **[#329][i329]** — primera capacidad nueva ejecutable, tras sus dependencias estrictas.
10. **[#330][i330]** — paridad con Orca tras #329.

[#326][i326] coordina esta tanda y no cuenta como otra implementación. #262/#285 siguen inmediatamente después; #146/#156 y la señal sencilla de #191 pueden comenzar en paralelo conforme estén disponibles sus entradas. La integración no sigue el orden de llegada de PR.

## 10. Qué no queremos construir

- Una reescritura del toolkit, otro orquestador o implementaciones divergentes por modo/proveedor.
- Otra base de datos, servicio, interfaz gráfica o framework genérico de plugins sin necesidad demostrada.
- Un analizador universal frontend/backend mantenido por CCT o analizadores propios para multitud de stacks.
- Importaciones completas de skills o sistemas externos de gobernanza; tampoco una nueva skill o agente por cada métrica.
- Scores arbitrarios de SRP, SOLID o calidad arquitectónica; bloqueos por longitud, LCOM, número de mocks o deuda legacy sin evidencia contextual.
- Refactorizaciones masivas de legacy no relacionadas con el cambio.
- Cobertura, mutation testing, contract testing o scanners indiscriminados como requisito universal.
- Integrar simultáneamente todos los scanners o basar gates únicamente en la severidad del proveedor.
- Convertir hipótesis, ausencia de evidencia u observaciones de scanner en defectos o vulnerabilidades confirmados.
- DORA inventado desde merges, releases, fixes de PR, iteraciones o velocidad del agente; ROI numérico sin datos.
- Adaptación automática de modelos o controles antes de disponer de comparativas fiables.
- Otra fase de regresiones si #251 y los controles actuales resuelven el problema de forma proporcionada.

Los renderers, las iniciativas independientes de knowledge/learning y otras mejoras secundarias no son prerrequisitos tácitos de 2.0. Pueden conservar valor propio sin ampliar el núcleo de esta entrega.

## 11. Cómo tomar decisiones durante el desarrollo

Ante una propuesta nueva, responder y dejar evidencia proporcional:

1. ¿Qué problema real resuelve?
2. ¿Ya existe una capacidad equivalente?
3. ¿Hay evidencia de que hace falta?
4. ¿Es necesaria para el objetivo de la issue?
5. ¿Aumenta innecesariamente la complejidad?
6. ¿Afecta a seguridad o contratos existentes?
7. ¿Qué verificaciones demostrarán que funciona?
8. ¿Qué coste añade en ejecución y mantenimiento?
9. ¿Puede implementarse de forma incremental?
10. ¿Debe formar parte de 2.0 o quedar para una evolución posterior?

**Si una recomendación contradice este documento, debe justificarse y documentarse la decisión antes de cambiar el rumbo.** El roadmap es estable, pero no inmutable. Los cambios deliberados deben enlazar su motivo, evidencia y aprobación cuando corresponda desde la issue/PR y actualizar esta referencia cuando alteren la estrategia. Una decisión explícita del propietario no se sustituye por una recomendación de auditoría.

Las issues mantienen el alcance y criterios ejecutables; las guías operativas se actualizan en el mismo PR que cambie comportamiento, configuración o esquema. Este documento no sustituye esos contratos ni autoriza a implementar funcionalidades durante su materialización.

## 12. Registro de decisiones y asuntos abiertos

### Decisiones aprobadas

| Decisión | Motivo y responsabilidad |
|---|---|
| Evolucionar la base existente y reutilizar reviews, evidencias y persistencia. | Evitar una reescritura y responsabilidades duplicadas. |
| Cinco modos y un plan compartido, separados de perfiles de modelos. | Configurar profundidad con decisiones inspeccionables y paridad nativo/Orca; #326–#330. |
| Rereview solo tras modificaciones posteriores relevantes que invaliden evidencia, también en Full. | Evitar repetición sin información nueva; los findings sin corregir conservan sus bloqueos; #326/#328/#329/#330. |
| #147 independiente y paralela, sin bloquear #327/#328. | La revisión de criterios aporta valor temprano sin constituir un prerrequisito del planner. |
| #294 con prioridad alta antes de nuevas superficies sensibles, sin bloquear contratos/planificación pura. | Proteger aislamiento y credenciales sin serializar trabajo independiente. |
| Reservar contexto de modo, versión, identidad/revisión, procedencia, configuración y motivos desde ExecutionPlan. | Habilitar #127 posteriormente sin implementar métricas en la primera entrega de contratos. |
| Calidad incremental con analizadores existentes, un lenguaje inicial y base/HEAD. | Evidencia reproducible y coste acotado; sin scores arbitrarios de SRP/SOLID, analizador universal ni otro reviewer; #331. |
| Mantener #189 como precedencia recomendable y respetar su rollback transaccional aprobado. | Reducir riesgo de integración sin exigir toda la cadena de refactorización ni cambiar la decisión del propietario. |
| Conservar #238-A/#238-B y la secuencia L-5 del propietario para la fase B. | No ampliar publicación desde runtime antes de sus garantías; no bloquear la entrega independiente de capacidades de proveedores. |
| Conservar decisiones de #294 sobre L1/L2, opt-out explícito y validación de plataformas. | La materialización no cambia políticas ya acordadas ni resuelve H-03/H-05. |
| M1–M4 candidato principal; M5 condicionado y M6 posterior; #332 opcional. | Priorizar capacidad funcional verificable antes que optimización o analytics sin datos. |

### Propuestas pendientes y decisiones que requieren datos

- **#219:** D-001, D-002 y D-003 siguen pendientes de aprobación. La publicación desde runtime no se presume decidida.
- **#237:** conservar sus definiciones y decisiones pendientes; la selección no elimina checks obligatorios de #290.
- **#290:** resolver en su issue cuándo evidencia CI puede satisfacer un check local no ejecutado, sin convertir desconocidos en éxitos.
- **#294:** H-03/H-05 y validaciones pendientes permanecen en la issue; no se resuelven al crear milestones.
- **#331/#332/#334:** selección inicial de lenguaje, analizador/checks y calibración concreta dentro de sus alcances; no se considera elegido todo el catálogo de herramientas estudiado.
- **#335/#336:** fuente real, atribución y semántica de producción antes de calcular DORA.
- **#127/#126:** conclusiones de efectividad y optimización dependen de muestras y comparativas adecuadas; no hay ROI garantizado.

### Hipótesis y dependencias condicionadas

Los experimentos E1–E4 de la auditoría no se ejecutan ni se dan por demostrados por este roadmap: E1 comprueba un criterio omitido; E2, el tratamiento de un cambio adicional legítimamente autorizado; E3, una conexión rota que mocks podrían ocultar; E4, una regresión del comportamiento previamente válido. La carencia de contrato puede estar identificada sin que un fallo operativo representativo haya sido observado.

La regla de alcance no debe convertir cualquier archivo adicional en defecto. Primero se comprueba el alcance vigente, autorizaciones y necesidad técnica. Una desviación material no justificada puede convertirse en finding; el experimento E2 precede a la corrección puntual prevista en #147, sin otro sistema de permisos.

La ruta host de #334 depende de #291; otras rutas no heredan ese bloqueo. #238-B solo condiciona #219 si se aprueba la decisión que lo requiere. Las correcciones operativas intercaladas requieren reproducción/atribución. La disponibilidad de datos de producción condiciona M5. Estas condiciones no se transforman en bloqueos generales al asignar milestones.

## 13. Referencias

- [Épica #326][i326], [issues del repositorio](https://github.com/datacas/code-cycle-toolkit/issues) y [milestones](https://github.com/datacas/code-cycle-toolkit/milestones). Las definiciones completas, tests, riesgos y exclusiones de las once issues están enlazadas en la tabla de la sección 9.
- Guías vigentes: [workflows](workflows.md), [configuración](configuration.md), [routing y modelos](routing.md), [proveedores](provider-contract.md), [review lifecycle](review-cycle.md), [verificación](verification.md) y [telemetría](telemetry.md).
- Garantías y diseño: [workspace por rol](role-workspace-policy.md), [permisos](host-permissions.md), [preparación de dependencias](dependency-preparation.md), [instrumentación](instrumentation.md) y [contribución](../CONTRIBUTING.md).
- Iniciativas relacionadas e independientes: [Repository Knowledge & Learning](repository-knowledge-learning-design.md) y [Knowledge Discovery backlog](repository-knowledge-discovery-backlog.md). No se importan como prerrequisitos de este roadmap.
- DORA: [definiciones de métricas](https://dora.dev/guides/dora-metrics/) y [ROI calculator](https://dora.dev/ai/roi/calculator). Informe utilizado: *The ROI of AI-assisted Software Development*, Google Cloud/DORA, edición **2026.1**, PDF de 60 páginas aportado por el propietario (`dora-roi-of-ai-assisted-software-development-2026.pdf`, copia local no incorporada por este PR). La auditoría utilizó especialmente pp. 4/30 sobre baseline y verificación, y pp. 24/35 sobre retorno e inversión.
- Inspiración evaluada, sin importación: [Uncle Bob skills](https://robert-hoffmann.github.io/uncle-bob/skills/), [fuentes originales](https://github.com/robert-hoffmann/uncle-bob), [SonarSource](https://www.sonarsource.com/developers/), [Aikido](https://www.aikido.dev/) y [Snyk](https://snyk.io/es/).
- Herramientas consideradas como opciones, no como una selección aprobada conjunta: [Semgrep](https://semgrep.dev/docs/), [Trivy](https://trivy.dev/), [Gitleaks](https://github.com/gitleaks/gitleaks), [OSV-Scanner](https://google.github.io/osv-scanner/), [Checkov](https://www.checkov.io/), [Syft](https://github.com/anchore/syft) y [OWASP ZAP](https://www.zaproxy.org/).

[i126]: https://github.com/datacas/code-cycle-toolkit/issues/126
[i127]: https://github.com/datacas/code-cycle-toolkit/issues/127
[i128]: https://github.com/datacas/code-cycle-toolkit/issues/128
[i144]: https://github.com/datacas/code-cycle-toolkit/issues/144
[i145]: https://github.com/datacas/code-cycle-toolkit/issues/145
[i146]: https://github.com/datacas/code-cycle-toolkit/issues/146
[i147]: https://github.com/datacas/code-cycle-toolkit/issues/147
[i155]: https://github.com/datacas/code-cycle-toolkit/issues/155
[i156]: https://github.com/datacas/code-cycle-toolkit/issues/156
[i157]: https://github.com/datacas/code-cycle-toolkit/issues/157
[i158]: https://github.com/datacas/code-cycle-toolkit/issues/158
[i159]: https://github.com/datacas/code-cycle-toolkit/issues/159
[i180]: https://github.com/datacas/code-cycle-toolkit/issues/180
[i183]: https://github.com/datacas/code-cycle-toolkit/issues/183
[i184]: https://github.com/datacas/code-cycle-toolkit/issues/184
[i185]: https://github.com/datacas/code-cycle-toolkit/issues/185
[i186]: https://github.com/datacas/code-cycle-toolkit/issues/186
[i187]: https://github.com/datacas/code-cycle-toolkit/issues/187
[i188]: https://github.com/datacas/code-cycle-toolkit/issues/188
[i189]: https://github.com/datacas/code-cycle-toolkit/issues/189
[i190]: https://github.com/datacas/code-cycle-toolkit/issues/190
[i191]: https://github.com/datacas/code-cycle-toolkit/issues/191
[i192]: https://github.com/datacas/code-cycle-toolkit/issues/192
[i199]: https://github.com/datacas/code-cycle-toolkit/issues/199
[i219]: https://github.com/datacas/code-cycle-toolkit/issues/219
[i226]: https://github.com/datacas/code-cycle-toolkit/issues/226
[i231]: https://github.com/datacas/code-cycle-toolkit/issues/231
[i237]: https://github.com/datacas/code-cycle-toolkit/issues/237
[i238]: https://github.com/datacas/code-cycle-toolkit/issues/238
[i245]: https://github.com/datacas/code-cycle-toolkit/issues/245
[i246]: https://github.com/datacas/code-cycle-toolkit/issues/246
[i251]: https://github.com/datacas/code-cycle-toolkit/issues/251
[i257]: https://github.com/datacas/code-cycle-toolkit/issues/257
[i259]: https://github.com/datacas/code-cycle-toolkit/issues/259
[i260]: https://github.com/datacas/code-cycle-toolkit/issues/260
[i261]: https://github.com/datacas/code-cycle-toolkit/issues/261
[i262]: https://github.com/datacas/code-cycle-toolkit/issues/262
[i275]: https://github.com/datacas/code-cycle-toolkit/issues/275
[i282]: https://github.com/datacas/code-cycle-toolkit/issues/282
[i284]: https://github.com/datacas/code-cycle-toolkit/issues/284
[i285]: https://github.com/datacas/code-cycle-toolkit/issues/285
[i288]: https://github.com/datacas/code-cycle-toolkit/issues/288
[i290]: https://github.com/datacas/code-cycle-toolkit/issues/290
[i291]: https://github.com/datacas/code-cycle-toolkit/issues/291
[i293]: https://github.com/datacas/code-cycle-toolkit/issues/293
[i294]: https://github.com/datacas/code-cycle-toolkit/issues/294
[i325]: https://github.com/datacas/code-cycle-toolkit/issues/325
[i326]: https://github.com/datacas/code-cycle-toolkit/issues/326
[i327]: https://github.com/datacas/code-cycle-toolkit/issues/327
[i328]: https://github.com/datacas/code-cycle-toolkit/issues/328
[i329]: https://github.com/datacas/code-cycle-toolkit/issues/329
[i330]: https://github.com/datacas/code-cycle-toolkit/issues/330
[i331]: https://github.com/datacas/code-cycle-toolkit/issues/331
[i332]: https://github.com/datacas/code-cycle-toolkit/issues/332
[i333]: https://github.com/datacas/code-cycle-toolkit/issues/333
[i334]: https://github.com/datacas/code-cycle-toolkit/issues/334
[i335]: https://github.com/datacas/code-cycle-toolkit/issues/335
[i336]: https://github.com/datacas/code-cycle-toolkit/issues/336
