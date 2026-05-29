# -*- coding: utf-8 -*-

# ***************************************************************************
#  Selector de Red Hidrica - Algoritmo Multisemilla (Líneas y Múltiples Puntos)
#  Autor: Matias Pose
#  Fecha: 2026-05-23
# ***************************************************************************

from qgis.PyQt.QtCore import QCoreApplication
from qgis.core import (
    QgsProcessing,
    QgsFeatureSink,
    QgsProcessingAlgorithm,
    QgsProcessingParameterVectorLayer,
    QgsProcessingParameterEnum,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterFeatureSink,
    QgsWkbTypes,
    QgsFeature,
    QgsGeometry,
    QgsPointXY
)
from collections import defaultdict


class RedHidricaAlgorithm(QgsProcessingAlgorithm):

    INPUT_LAYER = 'INPUT_LAYER'
    START_POINT_LAYER = 'START_POINT_LAYER'
    DIRECTION = 'DIRECTION'
    SELECT_FEATURES = 'SELECT_FEATURES'
    EXPORT_LAYER = 'EXPORT_LAYER'
    OUTPUT = 'OUTPUT'

    def initAlgorithm(self, config=None):
        # 1. Capa red hídrica
        self.addParameter(
            QgsProcessingParameterVectorLayer(
                self.INPUT_LAYER,
                self.tr('Capa red hídrica'),
                [QgsProcessing.TypeVectorLine]
            )
        )
        
        # 2. Capa opcional de puntos
        self.addParameter(
            QgsProcessingParameterVectorLayer(
                self.START_POINT_LAYER,
                self.tr('[Opcional] Capa de puntos de inicio (Soporta múltiple selección)'),
                [QgsProcessing.TypeVectorPoint],
                optional=True
            )
        )
        
        # 3. Dirección (Línea 51 corregida aquí)
        self.addParameter(
            QgsProcessingParameterEnum(
                self.DIRECTION,
                self.tr('Dirección del recorrido'),
                options=['Aguas abajo', 'Aguas arriba'],
                defaultValue=0
            )
        )
        
        # 4. Checkbox Seleccionar
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.SELECT_FEATURES,
                self.tr('Seleccionar vectores'),
                defaultValue=False
            )
        )
        
        # 5. Checkbox Exportar
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.EXPORT_LAYER,
                self.tr('Exportar a capa virtual'),
                defaultValue=False
            )
        )
        
        # 6. Salida
        self.addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT,
                self.tr('Capa virtual resultante'),
                type=QgsProcessing.TypeVectorLine,
                optional=True
            )
        )

    def point_key(self, pt):
        return (round(pt.x(), 6), round(pt.y(), 6))

    def processAlgorithm(self, parameters, context, feedback):
        layer = self.parameterAsVectorLayer(parameters, self.INPUT_LAYER, context)
        point_layer = self.parameterAsVectorLayer(parameters, self.START_POINT_LAYER, context)
        direction_idx = self.parameterAsEnum(parameters, self.DIRECTION, context)
        direction = "downstream" if direction_idx == 0 else "upstream"
        select_features = self.parameterAsBoolean(parameters, self.SELECT_FEATURES, context)
        export_layer = self.parameterAsBoolean(parameters, self.EXPORT_LAYER, context)

        if not layer:
            raise Exception(self.tr("La capa de red hídrica seleccionada no es válida."))

        ids_iniciales = set()
        puntos_clic_por_linea = {}

        # =====================================================
        # DETECTAR MODO DE INICIO (MÚLTIPLES PUNTOS VS LÍNEAS)
        # =====================================================
        if point_layer and point_layer.selectedFeatureCount() > 0:
            feedback.pushInfo(self.tr(f"Modo detectado: Procesando {point_layer.selectedFeatureCount()} puntos de inicio."))
            
            for feat_punto in point_layer.selectedFeatures():
                punto_geom = feat_punto.geometry()
                punto_xy = punto_geom.asPoint()
                
                min_dist = float('inf')
                best_fid = None
                
                for feat_linea in layer.getFeatures():
                    dist = feat_linea.geometry().distance(punto_geom)
                    if dist < min_dist:
                        min_dist = dist
                        best_fid = feat_linea.id()
                
                if best_fid is not None:
                    ids_iniciales.add(best_fid)
                    if best_fid not in puntos_clic_por_linea:
                        puntos_clic_por_linea[best_fid] = []
                    puntos_clic_por_linea[best_fid].append(punto_xy)
        else:
            feedback.pushInfo(self.tr("Modo detectado: Inicio desde líneas seleccionadas completas."))
            selected_line_ids = layer.selectedFeatureIds()
            if not selected_line_ids:
                raise Exception(self.tr("Atención: Debes seleccionar líneas en el mapa o proveer puntos seleccionados."))
            ids_iniciales = set(selected_line_ids)

        # =====================================================
        # CONSTRUCCIÓN DE LA TOPOLOGÍA EN MEMORIA
        # =====================================================
        feedback.pushInfo(self.tr("Analizando conectividad topológica general..."))
        downstream = defaultdict(list)
        upstream = defaultdict(list)
        feature_dict = {}
        lineas_cortadas_virtuales = []

        for feat in layer.getFeatures():
            feature_dict[feat.id()] = feat
            geom = feat.geometry()
            line = geom.asMultiPolyline()[0] if geom.isMultipart() else geom.asPolyline()

            if len(line) < 2:
                continue

            # Si esta línea tiene un punto de corte intermedio asignado
            if feat.id() in puntos_clic_por_linea:
                punto_clic = puntos_clic_por_linea[feat.id()][0]
                pt_geom = QgsGeometry.fromPointXY(punto_clic)
                loc = geom.nearestPoint(pt_geom)
                pt_intermedio = loc.asPoint()
                
                geom_corte = QgsGeometry.fromPointXY(pt_intermedio)
                dist_corte = geom.lineLocatePoint(geom_corte)
                
                # Cortar la geometría en memoria
                if direction == "downstream":
                    linea_viaje = [pt_intermedio] + [p for p in line if geom.lineLocatePoint(QgsGeometry.fromPointXY(p)) > dist_corte]
                else:
                    linea_viaje = [p for p in line if geom.lineLocatePoint(QgsGeometry.fromPointXY(p)) < dist_corte] + [pt_intermedio]
                
                if len(linea_viaje) >= 2:
                    line = linea_viaje
                    lineas_cortadas_virtuales.append((feat.id(), QgsGeometry.fromPolylineXY(linea_viaje)))

            start = self.point_key(line[0])
            end = self.point_key(line[-1])

            downstream[start].append((end, feat.id()))
            upstream[end].append((start, feat.id()))

        # =====================================================
        # RECORRIDO MULTISEMILLA
        # =====================================================
        feedback.pushInfo(self.tr("Iniciando rastreo de flujos combinados..."))
        visited_features = set()
        stack = list(ids_iniciales)

        while stack:
            if feedback.isCanceled():
                break

            current_fid = stack.pop()
            if current_fid in visited_features:
                continue

            visited_features.add(current_fid)
            current_feat = feature_dict.get(current_fid)
            if not current_feat:
                continue

            geom = current_feat.geometry()
            line = geom.asMultiPolyline()[0] if geom.isMultipart() else geom.asPolyline()

            if len(line) < 2:
                continue

            start = self.point_key(line[0])
            end = self.point_key(line[-1])

            if direction == "downstream":
                neighbors = downstream.get(end, [])
            else:
                neighbors = upstream.get(start, [])

            for next_node, next_fid in neighbors:
                if next_fid not in visited_features:
                    stack.append(next_fid)

        # =====================================================
        # ENTREGA DE RESULTADOS
        # =====================================================
        if select_features:
            layer.selectByIds(list(visited_features))

        sink = None
        output_id = None
        if export_layer:
            (sink, output_id) = self.parameterAsSink(
                parameters, self.OUTPUT, context, layer.fields(), QgsWkbTypes.LineString, layer.crs()
            )

            dicc_cortes = dict(lineas_cortadas_virtuales)

            for fid in visited_features:
                if feedback.isCanceled():
                    break
                feat = feature_dict[fid]
                if fid in dicc_cortes:
                    feat.setGeometry(dicc_cortes[fid])
                sink.addFeature(feat, QgsFeatureSink.FastInsert)

        feedback.pushInfo(self.tr(f"Proceso completado. Total de tramos consolidados encontrados: {len(visited_features)}"))
        return {self.OUTPUT: output_id}

    def name(self):
        return 'seleccion_red_hidrica'

    def displayName(self):
        return self.tr('Selección de Red Hídrica')

    def group(self):
        return self.tr('Análisis de Redes')

    def groupId(self):
        return 'analisis_redes'

    def shortHelpString(self):
        return self.tr(
            "<h2>Manejo</h2>"
            "Tiene dos formas de correr la herramienta:<br><br>"
            "<b>1- Selección por vector completo:</b> Seleccionar un vector de la red, definir los parámetros "
            "de lo que desee obtener (si solo la selección de los vectores, una nueva capa con la selección o ambos) "
            "y si quiere las aguas arriba o abajo. De esta manera obtendrá el resultado sobre los vectores enteros.<br><br>"
            "<b>2- Selección por punto intermedio:</b> Confeccionar una capa con los puntos sobre los que quiere consultar la red, "
            "seleccionar uno de los puntos o varios, definir los parámetros de lo que desee obtener (si solo la selección de los "
            "vectores, una nueva capa con la selección o ambos) y si quiere las aguas arriba o abajo. De esta manera obtendrá el "
            "resultado recortado hasta los puntos seleccionados."
        )

    def tr(self, string):
        return QCoreApplication.translate('Processing', string)

    def createInstance(self):
        return RedHidricaAlgorithm()