#include "RigUnit_MutantSolve.h"

#include "AnimationCoreLibrary.h"
#include "Rigs/RigHierarchy.h"
#include "Units/RigUnitContext.h"
#include "mrig.h"

#include UE_INLINE_GENERATED_CPP_BY_NAME(RigUnit_MutantSolve)

using mrig::M4;
using mrig::V3;

namespace
{
	// Maya is Y up and right handed, Unreal Z up and left handed: swapping Y and Z does both.
	M4 SwapColumns(M4 M)
	{
		for (int32 Row = 0; Row < 4; ++Row)
		{
			Swap(M[Row * 4 + 1], M[Row * 4 + 2]);
		}
		return M;
	}

	M4 SwapRows(M4 M)
	{
		for (int32 Column = 0; Column < 4; ++Column)
		{
			Swap(M[4 + Column], M[8 + Column]);
		}
		return M;
	}

	M4 ToM4(const FMatrix& M)
	{
		M4 Result;
		for (int32 Index = 0; Index < 16; ++Index)
		{
			Result[Index] = M.M[Index / 4][Index % 4];
		}
		return Result;
	}

	/** An FTransform has no shear: when the matrix does, the axes are squared up from X. */
	FTransform ToTransform(const M4& M)
	{
		M4 Axes = mrig::ortho(M);
		FVector Scale(mrig::length(M.row(0)), mrig::length(M.row(1)), mrig::length(M.row(2)));
		if (mrig::mirrored(M))
		{
			Scale.X = -Scale.X;
			for (int32 Index = 0; Index < 3; ++Index)
			{
				Axes[Index] = -Axes[Index];
			}
		}
		const mrig::Q4 Q = mrig::matrix_quat(Axes);
		return FTransform(FQuat(Q.x, Q.y, Q.z, Q.w).GetNormalized(), FVector(M[12], M[13], M[14]), Scale);
	}

	constexpr EEulerRotationOrder Orders[6] = {EEulerRotationOrder::XYZ, EEulerRotationOrder::YZX, EEulerRotationOrder::ZXY,
											   EEulerRotationOrder::XZY, EEulerRotationOrder::YXZ, EEulerRotationOrder::ZYX};
}

struct FMutantRigBinding
{
	struct FControl
	{
		FRigControlElement* Element = nullptr;
		int32 Space = INDEX_NONE;
		int32 Parent = INDEX_NONE, World = INDEX_NONE, Shown = INDEX_NONE;		// outputs
		int32 Values[9];														// inputs: translate, rotate, scale
		int32 Order = INDEX_NONE;
	};
	struct FJoint
	{
		int32 Bone, World;
		M4 ToBone;
	};
	struct FChannel
	{
		FRigControlElement* Element;
		int32 Input;
		double Scale;
	};
	struct FShape
	{
		int32 Curve, Weight;
	};

	mrig::Program Program;
	TWeakObjectPtr<const UMutantRigAsset> Asset;
	const uint8* Data = nullptr;				// changes when the asset is imported again
	const URigHierarchy* Hierarchy = nullptr;
	uint32 Topology = 0;
	TArray<FControl> Controls;
	TArray<FJoint> Joints;
	TArray<FChannel> Channels;
	TArray<FShape> Shapes;
	int32 Clock = INDEX_NONE;					// input with the time in frames, if something moves by itself

	bool Fits(const UMutantRigAsset* InAsset, const URigHierarchy* InHierarchy) const
	{
		return Asset == InAsset && Data == InAsset->Program.GetData() && Hierarchy == InHierarchy && Topology == InHierarchy->GetTopologyVersion();
	}

	bool Bind(const UMutantRigAsset* InAsset, URigHierarchy* InHierarchy)
	{
		Asset = InAsset;
		Data = InAsset->Program.GetData();
		Hierarchy = InHierarchy;
		Topology = InHierarchy->GetTopologyVersion();
		if (!Program.load(InAsset->Program.GetData(), InAsset->Program.Num()))
		{
			return false;
		}
		TMap<FString, int32> Inputs, Outputs;
		for (size_t Index = 0; Index < Program.inputs.size(); ++Index)
		{
			Inputs.Add(UTF8_TO_TCHAR(Program.inputs[Index].name.c_str()), int32(Index));
			if (Program.inputs[Index].name.ends_with(".outTime"))
			{
				Clock = int32(Index);
			}
		}
		for (size_t Index = 0; Index < Program.outputs.size(); ++Index)
		{
			Outputs.Add(UTF8_TO_TCHAR(Program.outputs[Index].name.c_str()), int32(Index));
		}
		const auto Find = [](const TMap<FString, int32>& Map, const FString& Name)
		{
			const int32* Found = Map.Find(Name);
			return Found ? *Found : INDEX_NONE;
		};
		for (FRigControlElement* Element : InHierarchy->GetControls())
		{
			const FString Name = Element->GetName();
			FControl Control;
			Control.Element = Element;
			Control.Parent = Find(Outputs, Name + TEXT(".parentMatrix"));
			Control.World = Find(Outputs, Name + TEXT(".worldMatrix"));
			Control.Shown = Find(Outputs, Name + TEXT(".shown"));
			Control.Space = InHierarchy->GetIndex(FRigElementKey(*(TEXT("SPACE_") + Name), ERigElementType::Null));
			if (Control.Parent == INDEX_NONE || Control.World == INDEX_NONE || Control.Space == INDEX_NONE)
			{
				continue;
			}
			const TCHAR* Kinds[3] = {TEXT(".translate"), TEXT(".rotate"), TEXT(".scale")};
			const TCHAR* Axes[3] = {TEXT("X"), TEXT("Y"), TEXT("Z")};
			for (int32 Index = 0; Index < 9; ++Index)
			{
				Control.Values[Index] = Find(Inputs, Name + Kinds[Index / 3] + Axes[Index % 3]);
			}
			Control.Order = Find(Inputs, Name + TEXT(".RotateOrder"));
			Controls.Add(Control);
		}
		for (const FMutantRigJoint& Joint : InAsset->Joints)
		{
			const int32 Bone = InHierarchy->GetIndex(FRigElementKey(Joint.Bone, ERigElementType::Bone));
			const int32 World = Find(Outputs, Joint.Bone.ToString() + TEXT(".worldMatrix"));
			if (Bone != INDEX_NONE && World != INDEX_NONE)
			{
				const M4 Rest = ToM4(InHierarchy->GetInitialGlobalTransform(Bone).ToMatrixWithScale());
				Joints.Add({Bone, World, mrig::mmul(SwapColumns(Rest), ToM4(Joint.BindInverse))});
			}
		}
		Joints.Sort([](const FJoint& A, const FJoint& B) { return A.Bone < B.Bone; });		// parents first
		for (const FMutantRigChannel& Channel : InAsset->Channels)
		{
			FRigControlElement* Element = InHierarchy->Find<FRigControlElement>(FRigElementKey(Channel.Channel, ERigElementType::Control));
			const int32 Input = Find(Inputs, Channel.Input);
			if (Element && Input != INDEX_NONE)
			{
				Channels.Add({Element, Input, Channel.Scale});
			}
		}
		for (const FMutantRigShape& Shape : InAsset->Shapes)
		{
			const int32 Curve = InHierarchy->GetIndex(FRigElementKey(Shape.Curve, ERigElementType::Curve)), Weight = Find(Outputs, Shape.Output);
			if (Curve != INDEX_NONE && Weight != INDEX_NONE)
			{
				Shapes.Add({Curve, Weight});
			}
		}
		return true;
	}

	/** Matrix of a control's own channels, after sending them to the rig. */
	M4 ReadControl(URigHierarchy* InHierarchy, const FControl& Control)
	{
		const FTransform Local = InHierarchy->GetLocalTransform(Control.Element->GetIndex());
		const EEulerRotationOrder Wanted = InHierarchy->GetControlPreferredEulerRotationOrder(Control.Element);
		int32 Order = 0;
		while (Order < 5 && Orders[Order] != Wanted)
		{
			++Order;
		}
		const FQuat Q = Local.GetRotation();
		const M4 Rotation = mrig::quat_matrix({Q.X, Q.Y, Q.Z, Q.W});
		// The angles an animator typed, turns included, as long as they still say the same as the rotation.
		const FVector Typed = InHierarchy->GetControlPreferredEulerAngles(Control.Element, Wanted);
		V3 Angles;
		if (FMath::Abs(AnimationCore::QuatFromEuler(Typed, Wanted, true) | Q) > 1.0 - 1e-10)
		{
			Angles = {-FMath::DegreesToRadians(Typed.X), -FMath::DegreesToRadians(Typed.Y), FMath::DegreesToRadians(Typed.Z)};
		}
		else
		{
			Angles = mrig::matrix_euler(Rotation, Order);
		}
		const FVector T = Local.GetTranslation(), S = Local.GetScale3D();
		const double Values[9] = {T.X, T.Y, T.Z, Angles.x, Angles.y, Angles.z, S.X, S.Y, S.Z};
		for (int32 Index = 0; Index < 9; ++Index)
		{
			if (Control.Values[Index] != INDEX_NONE)
			{
				Program.set(Control.Values[Index], Values[Index]);
			}
		}
		if (Control.Order != INDEX_NONE)
		{
			Program.set(Control.Order, Order);
		}
		return mrig::scaled_rows(Rotation, {S.X, S.Y, S.Z}, {T.X, T.Y, T.Z});
	}

	void Run(URigHierarchy* InHierarchy, double Seconds)
	{
		if (Clock != INDEX_NONE)
		{
			Program.set(Clock, Seconds * Asset->FramesPerSecond);
		}
		for (const FChannel& Channel : Channels)
		{
			const FRigControlValue Value = InHierarchy->GetControlValue(Channel.Element, ERigControlValueType::Current);
			double Number = 0.0;
			switch (Channel.Element->Settings.ControlType)
			{
			case ERigControlType::Bool: Number = Value.Get<bool>() ? 1.0 : 0.0; break;
			case ERigControlType::Integer: Number = Value.Get<int32>(); break;
			default: Number = Value.Get<float>(); break;
			}
			Program.set(Channel.Input, Number * Channel.Scale);
		}
		TArray<M4, TInlineAllocator<256>> Locals;
		for (const FControl& Control : Controls)
		{
			Locals.Add(ReadControl(InHierarchy, Control));
		}
		Program.evaluate();
		for (int32 Index = 0; Index < Controls.Num(); ++Index)
		{
			const FControl& Control = Controls[Index];
			M4 Space = mrig::m4(Program.output(Control.Parent));
			const M4 World = mrig::m4(Program.output(Control.World)), Plain = mrig::mmul(Locals[Index], Space);
			// A control may do more than its channels say (a sliding pivot, a driven scale): its space makes up for it.
			double Off = 0.0;
			for (int32 Element = 0; Element < 16; ++Element)
			{
				Off = FMath::Max(Off, FMath::Abs(World[Element] - Plain[Element]));
			}
			const V3 Size = mrig::cross(Locals[Index].row(0), Locals[Index].row(1));
			if (Off > 1e-3 && FMath::Abs(mrig::dot(Size, Locals[Index].row(2))) > 1e-9)
			{
				Space = mrig::mmul(mrig::minv(Locals[Index]), World);
			}
			// If squaring up a sheared space moved the control, move it back: at least its origin is exact.
			FTransform Placed = ToTransform(SwapColumns(Space));
			const FVector Local(Locals[Index][12], Locals[Index][13], Locals[Index][14]);
			Placed.AddToTranslation(FVector(World[12], World[14], World[13]) - Placed.TransformPosition(Local));
			InHierarchy->SetGlobalTransform(Control.Space, Placed, true);
			if (Control.Shown != INDEX_NONE)
			{
				InHierarchy->SetControlVisibility(Control.Element, *Program.output(Control.Shown) != 0.0);
			}
		}
		for (const FJoint& Joint : Joints)
		{
			const M4 World = mrig::mmul(Joint.ToBone, mrig::m4(Program.output(Joint.World)));
			InHierarchy->SetGlobalTransform(Joint.Bone, ToTransform(SwapColumns(World)), true);
		}
		for (const FShape& Shape : Shapes)
		{
			InHierarchy->SetCurveValueByIndex(Shape.Curve, float(*Program.output(Shape.Weight)));
		}
	}
};

FRigUnit_MutantSolve_Execute()
{
	DECLARE_SCOPE_HIERARCHICAL_COUNTER_RIGUNIT()

	URigHierarchy* Hierarchy = ExecuteContext.Hierarchy;
	if (!Hierarchy || !Rig)
	{
		return;
	}
	if (!WorkData.Binding || !WorkData.Binding->Fits(Rig, Hierarchy))
	{
		TSharedPtr<FMutantRigBinding> Binding = MakeShared<FMutantRigBinding>();
		if (!Binding->Bind(Rig, Hierarchy))
		{
			UE_CONTROLRIG_RIGUNIT_REPORT_ERROR(TEXT("%s: %s"), *Rig->GetName(), UTF8_TO_TCHAR(Binding->Program.error().c_str()));
			return;
		}
		WorkData.Binding = Binding;
	}
	WorkData.Binding->Run(Hierarchy, ExecuteContext.GetAbsoluteTime<double>());
}
