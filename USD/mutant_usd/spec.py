"""Node vocabulary of a Mutant rig graph: which inputs of each node type are stored.

Attributes are always the leaves: a float3 is stored as its three children, so
a wire can drive one axis. Angles are radians, lengths centimetres (what Maya
nodes compute with internally).
"""


def xyz(*names):
    return [n + a for n in names for a in 'XYZ']


def rgb(*names):
    return [n + a for n in names for a in 'RGB']


TRS = xyz('translate', 'rotate', 'scale')
TRANSFORM = TRS + ['shearXY', 'shearXZ', 'shearYZ', 'rotateOrder', 'offsetParentMatrix',
                   'inheritsTransform', 'visibility'] + xyz(
    'rotatePivot', 'rotatePivotTranslate', 'scalePivot', 'scalePivotTranslate', 'rotateAxis')
JOINT = TRANSFORM + ['segmentScaleCompensate'] + xyz('jointOrient', 'inverseScale', 'preferredAngle')
CONSTRAINT_OUT = ['constraintParentInverseMatrix', 'constraintRotateOrder', 'enableRestPosition', 'interpType'] + xyz(
    'constraintRotatePivot', 'constraintRotateTranslate', 'constraintJointOrient',
    'restTranslate', 'restRotate')
TARGET = ['targetParentMatrix', 'targetRotateOrder', 'targetScaleCompensate', 'targetWeight'] + xyz(
    'targetTranslate', 'targetRotate', 'targetScale', 'targetRotatePivot', 'targetRotateTranslate',
    'targetJointOrient', 'targetInverseScale')

# plain inputs
INPUTS = {
    'transform': TRANSFORM,
    'joint': JOINT,
    'ikHandle': TRANSFORM + xyz('poleVector') + [
        'twist', 'roll', 'ikBlend', 'snapEnable', 'dTwistControlEnable', 'dWorldUpType', 'dForwardAxis',
        'dWorldUpAxis', 'dWorldUpMatrix', 'dWorldUpMatrixEnd', 'dTwistValueType', 'dTwistStart', 'dTwistEnd',
        'rootOnCurve', 'offset', 'inCurve'] + xyz('dWorldUpVector', 'dWorldUpVectorEnd'),
    'ikEffector': TRANSFORM,
    'locator': xyz('localPosition', 'localScale') + ['visibility'],
    'network': [],
    'unitConversion': ['input', 'inputX', 'inputY', 'inputZ', 'conversionFactor'],
    'multiplyDivide': ['operation'] + xyz('input1', 'input2'),
    'plusMinusAverage': ['operation'],
    'blendColors': ['blender'] + rgb('color1', 'color2'),
    'clamp': rgb('min', 'max', 'input'),
    'condition': ['operation', 'firstTerm', 'secondTerm'] + rgb('colorIfTrue', 'colorIfFalse'),
    'lessThan': ['input1', 'input2'],
    'remapValue': ['inputValue', 'inputMin', 'inputMax', 'outputMin', 'outputMax'],
    'pairBlend': ['weight', 'rotateOrder', 'rotInterpolation', 'rotateMode'] + [
        name + a + n for a in 'XYZ' for name, n in (('inTranslate', '1'), ('inTranslate', '2'), ('inRotate', '1'), (
            'inRotate', '2'), ('translate', 'Mode'))],
    'reverse': xyz('input'),
    'setRange': xyz('value', 'min', 'max', 'oldMin', 'oldMax'),
    'sin': ['input'],
    'floatMath': ['operation', 'floatA', 'floatB'],
    'floatConstant': ['inFloat'],
    'animCurveUU': ['input'],               # driven keys: the exporter adds their spans
    'animCurveUA': ['input'],
    'animCurveUL': ['input'],
    'blendTwoAttr': ['attributesBlender'],
    'blendWeighted': [],
    'combinationShape': ['combinationMethod'],
    'animBlendNodeAdditiveDA': ['inputA', 'inputB', 'weightA', 'weightB'],
    'angleBetween': xyz('vector1', 'vector2'),
    'axisAngleToQuat': ['inputAngle'] + xyz('inputAxis'),
    'vectorProduct': ['operation', 'normalizeOutput', 'matrix'] + xyz('input1', 'input2'),
    'distanceBetween': ['inMatrix1', 'inMatrix2'] + xyz('point1', 'point2'),
    'distanceDimShape': xyz('startPoint', 'endPoint'),
    'composeMatrix': ['useEulerRotation', 'inputRotateOrder', 'inputQuatW', 'inputShearX', 'inputShearY', 'inputShearZ']
                     + xyz('inputTranslate', 'inputRotate', 'inputScale', 'inputQuat'),
    'decomposeMatrix': ['inputMatrix', 'inputRotateOrder'],
    'eulerToQuat': xyz('inputRotate') + ['inputRotateOrder'],
    'quatToEuler': xyz('inputQuat') + ['inputQuatW', 'inputRotateOrder'],
    'inverseMatrix': ['inputMatrix'],
    'fourByFourMatrix': ['in{}{}'.format(i, j) for i in range(4) for j in range(4)],
    'pointMatrixMult': ['inMatrix', 'vectorMultiply'] + xyz('inPoint'),
    'multDoubleLinear': ['input1', 'input2'],
    'addDoubleLinear': ['input1', 'input2'],
    'multMatrix': [],
    'wtAddMatrix': [],
    'pickMatrix': ['inputMatrix', 'useTranslate', 'useRotate', 'useScale', 'useShear'],
    'blendMatrix': ['inputMatrix', 'envelope', 'preSpaceMatrix', 'postSpaceMatrix'],
    'aimMatrix': ['inputMatrix', 'envelope', 'preSpaceMatrix', 'postSpaceMatrix', 'primaryMode', 'secondaryMode',
                  'primaryTargetMatrix', 'secondaryTargetMatrix'] + xyz(
        'primaryInputAxis', 'primaryTargetVector', 'secondaryInputAxis', 'secondaryTargetVector'),
    'parentConstraint': CONSTRAINT_OUT,
    'orientConstraint': CONSTRAINT_OUT + ['scaleCompensate'] + xyz('offset', 'inverseScale'),
    'pointConstraint': CONSTRAINT_OUT + xyz('offset'),
    'poleVectorConstraint': CONSTRAINT_OUT + ['pivotSpace'] + xyz('offset'),
    'aimConstraint': ['constraintParentInverseMatrix', 'constraintRotateOrder', 'worldUpType', 'worldUpMatrix',
                      'scaleCompensate'] + xyz(
        'constraintTranslate', 'constraintRotatePivot', 'constraintRotateTranslate', 'constraintJointOrient',
        'inverseScale', 'aimVector', 'upVector', 'worldUpVector', 'offset', 'restRotate'),
    'scaleConstraint': ['constraintParentInverseMatrix', 'constraintScaleCompensate', 'enableRestPosition']
                       + xyz('constraintInverseScale', 'offset', 'restScale'),
    'nurbsSurface': ['create', 'visibility'],
    'nurbsCurve': ['create', 'visibility'],
    'bezierCurve': ['create', 'visibility'],
    'uvPin': ['deformedGeometry', 'normalAxis', 'tangentAxis', 'normalizedIsoParms',
              'relativeSpaceMode', 'relativeSpaceMatrix'],
    'motionPath': ['geometryPath', 'uValue', 'fractionMode'],
    'curveInfo': ['inputCurve'],
    'pointOnCurveInfo': ['inputCurve', 'parameter', 'turnOnPercentage'],
    'follicle': ['inputSurface', 'inputWorldMatrix', 'parameterU', 'parameterV'],
    'pointOnSurfaceInfo': ['inputSurface', 'parameterU', 'parameterV', 'turnOnPercentage'],
    'closestPointOnSurface': ['inputSurface'] + xyz('inPosition'),
    'time': ['outTime', 'framesPerSecond'],  # the clock of the scene, in frames: every host feeds it its own
    'wire': ['envelope', 'crossingEffect', 'tension', 'rotation'],
    'skinCluster': ['geomMatrix', 'envelope'],
    'blendShape': ['envelope'],
}

# Maya 2026 renamed some nodes: the old name makes the new one
RENAMED = {'pointMatrixMultDL': 'pointMatrixMult', 'multDL': 'multDoubleLinear', 'addDL': 'addDoubleLinear',
           'timeToUnitConversion': 'unitConversion'}        # the exporter turns its factor from ticks into frames

# array inputs: array attribute -> leaves of each element ('' = the element itself)
ARRAYS = {
    'plusMinusAverage': {'input1D': [''], 'input3D': ['input3Dx', 'input3Dy', 'input3Dz']},
    'blendTwoAttr': {'input': ['']},
    'blendWeighted': {'input': [''], 'weight': ['']},
    'combinationShape': {'inputWeight': ['']},
    'multMatrix': {'matrixIn': ['']},
    'wtAddMatrix': {'wtMatrix': ['matrixIn', 'weightIn']},
    'blendMatrix': {'target': ['targetMatrix', 'useMatrix', 'weight', 'translateWeight', 'rotateWeight',
                               'scaleWeight', 'shearWeight']},
    'parentConstraint': {'target': TARGET + xyz('targetOffsetTranslate', 'targetOffsetRotate')},
    'orientConstraint': {'target': TARGET},
    'pointConstraint': {'target': TARGET},
    'poleVectorConstraint': {'target': TARGET},
    'aimConstraint': {'target': ['targetParentMatrix', 'targetWeight'] + xyz(
        'targetTranslate', 'targetRotatePivot', 'targetRotateTranslate')},
    'remapValue': {'value': ['value_Position', 'value_FloatValue', 'value_Interp'],
                   'color': ['color_Position', 'color_Interp'] + rgb('color_Color')},
    'wire': {'dropoffDistance': [''], 'scale': ['']},
    'scaleConstraint': {'target': ['targetParentMatrix', 'targetWeight'] + xyz('targetScale')},
    'uvPin': {'coordinate': ['coordinateU', 'coordinateV']},
    'skinCluster': {'matrix': [''], 'bindPreMatrix': ['']},
    'nurbsCurve': {'controlPoints': ['xValue', 'yValue', 'zValue']},
    'bezierCurve': {'controlPoints': ['xValue', 'yValue', 'zValue']},
}

DAG = {'transform', 'joint', 'ikHandle', 'ikEffector'}
# the limits of a transform: {attribute: what turns its minimum on, the minimum, the same for the maximum}
LIMITS = {attr: ['{}{}{}Limit{}'.format(side, {'t': 'Trans', 'r': 'Rot', 's': 'Scale'}[attr[0]], attr[-1], end)
                 for side in ('min', 'max') for end in ('Enable', '')] for attr in TRS}
MATRIX_ATTRS = {'offsetParentMatrix', 'matrixIn', 'inMatrix', 'inputMatrix', 'targetMatrix', 'matrix', 'bindPreMatrix',
                'geomMatrix', 'pivotSpace', 'inMatrix1', 'inMatrix2', 'relativeSpaceMatrix', 'dWorldUpMatrix',
                'dWorldUpMatrixEnd', 'preSpaceMatrix', 'postSpaceMatrix', 'targetParentMatrix',
                'constraintParentInverseMatrix', 'primaryTargetMatrix', 'secondaryTargetMatrix', 'worldUpMatrix',
                'inputWorldMatrix'}
GEO_ATTRS = {'create', 'deformedGeometry', 'geometryPath', 'inputCurve', 'inCurve', 'inputGeometry', 'targetGeometry',
             'inputSurface', 'baseWire', 'deformedWire'}
