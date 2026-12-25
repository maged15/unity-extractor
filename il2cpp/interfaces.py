"""The members of .NET's own interfaces, one interface a line: name, then method:what it returns;parameters.

A build leaves out an interface method that nothing in the game calls, and with it the code in every class that has the interface.
The real class library still asks for it: a class without it cannot even be loaded. `#` marks a value type, `!0` a type parameter.
"""
MEMBERS = {row.split(' ', 1)[0]: [(m.split(':')[0], m.split(':')[1].split(';')) for m in row.split(' ')[1:]] for row in """\
System.Buffers.IBufferWriter`1 Advance:System.Void;System.Int32 GetMemory:#System.Memory`1<!0>;System.Int32 GetSpan:#System.Span`1<!0>;System.Int32
System.Buffers.IMemoryOwner`1 get_Memory:#System.Memory`1<!0>
System.Buffers.IPinnable Pin:#System.Buffers.MemoryHandle;System.Int32 Unpin:System.Void
System.Collections.Generic.IAsyncEnumerable`1 GetAsyncEnumerator:System.Collections.Generic.IAsyncEnumerator`1<!0>;#System.Threading.CancellationToken
System.Collections.Generic.IAsyncEnumerator`1 MoveNextAsync:#System.Threading.Tasks.ValueTask`1<System.Boolean> get_Current:!0
System.Collections.Generic.ICollection`1 get_Count:System.Int32 get_IsReadOnly:System.Boolean Add:System.Void;!0 Clear:System.Void Contains:System.Boolean;!0 CopyTo:System.Void;!0[];System.Int32 Remove:System.Boolean;!0
System.Collections.Generic.IComparer`1 Compare:System.Int32;!0;!0
System.Collections.Generic.IDictionary`2 get_Item:!1;!0 set_Item:System.Void;!0;!1 get_Keys:System.Collections.Generic.ICollection`1<!0> get_Values:System.Collections.Generic.ICollection`1<!1> ContainsKey:System.Boolean;!0 Add:System.Void;!0;!1 Remove:System.Boolean;!0 TryGetValue:System.Boolean;!0;&!1
System.Collections.Generic.IEnumerable`1 GetEnumerator:System.Collections.Generic.IEnumerator`1<!0>
System.Collections.Generic.IEnumerator`1 get_Current:!0
System.Collections.Generic.IEqualityComparer`1 Equals:System.Boolean;!0;!0 GetHashCode:System.Int32;!0
System.Collections.Generic.IList`1 get_Item:!0;System.Int32 set_Item:System.Void;System.Int32;!0 IndexOf:System.Int32;!0 Insert:System.Void;System.Int32;!0 RemoveAt:System.Void;System.Int32
System.Collections.Generic.IReadOnlyCollection`1 get_Count:System.Int32
System.Collections.Generic.IReadOnlyDictionary`2 ContainsKey:System.Boolean;!0 TryGetValue:System.Boolean;!0;&!1 get_Item:!1;!0 get_Keys:System.Collections.Generic.IEnumerable`1<!0> get_Values:System.Collections.Generic.IEnumerable`1<!1>
System.Collections.Generic.IReadOnlyList`1 get_Item:!0;System.Int32
System.Collections.Generic.ISet`1 Add:System.Boolean;!0 UnionWith:System.Void;System.Collections.Generic.IEnumerable`1<!0> IntersectWith:System.Void;System.Collections.Generic.IEnumerable`1<!0> ExceptWith:System.Void;System.Collections.Generic.IEnumerable`1<!0> SymmetricExceptWith:System.Void;System.Collections.Generic.IEnumerable`1<!0> IsSubsetOf:System.Boolean;System.Collections.Generic.IEnumerable`1<!0> IsSupersetOf:System.Boolean;System.Collections.Generic.IEnumerable`1<!0> IsProperSupersetOf:System.Boolean;System.Collections.Generic.IEnumerable`1<!0> IsProperSubsetOf:System.Boolean;System.Collections.Generic.IEnumerable`1<!0> Overlaps:System.Boolean;System.Collections.Generic.IEnumerable`1<!0> SetEquals:System.Boolean;System.Collections.Generic.IEnumerable`1<!0>
System.Collections.ICollection CopyTo:System.Void;System.Array;System.Int32 get_Count:System.Int32 get_SyncRoot:System.Object get_IsSynchronized:System.Boolean
System.Collections.IComparer Compare:System.Int32;System.Object;System.Object
System.Collections.IDictionary get_Item:System.Object;System.Object set_Item:System.Void;System.Object;System.Object get_Keys:System.Collections.ICollection get_Values:System.Collections.ICollection Contains:System.Boolean;System.Object Add:System.Void;System.Object;System.Object Clear:System.Void get_IsReadOnly:System.Boolean get_IsFixedSize:System.Boolean GetEnumerator:System.Collections.IDictionaryEnumerator Remove:System.Void;System.Object
System.Collections.IDictionaryEnumerator get_Key:System.Object get_Value:System.Object get_Entry:#System.Collections.DictionaryEntry
System.Collections.IEnumerable GetEnumerator:System.Collections.IEnumerator
System.Collections.IEnumerator MoveNext:System.Boolean get_Current:System.Object Reset:System.Void
System.Collections.IEqualityComparer Equals:System.Boolean;System.Object;System.Object GetHashCode:System.Int32;System.Object
System.Collections.IHashCodeProvider GetHashCode:System.Int32;System.Object
System.Collections.IList get_Item:System.Object;System.Int32 set_Item:System.Void;System.Int32;System.Object Add:System.Int32;System.Object Contains:System.Boolean;System.Object Clear:System.Void get_IsReadOnly:System.Boolean get_IsFixedSize:System.Boolean IndexOf:System.Int32;System.Object Insert:System.Void;System.Int32;System.Object Remove:System.Void;System.Object RemoveAt:System.Void;System.Int32
System.Collections.IStructuralComparable CompareTo:System.Int32;System.Object;System.Collections.IComparer
System.Collections.IStructuralEquatable Equals:System.Boolean;System.Object;System.Collections.IEqualityComparer GetHashCode:System.Int32;System.Collections.IEqualityComparer
System.Collections.Specialized.INotifyCollectionChanged add_CollectionChanged:System.Void;System.Collections.Specialized.NotifyCollectionChangedEventHandler remove_CollectionChanged:System.Void;System.Collections.Specialized.NotifyCollectionChangedEventHandler
System.Collections.Specialized.IOrderedDictionary get_Item:System.Object;System.Int32 set_Item:System.Void;System.Int32;System.Object GetEnumerator:System.Collections.IDictionaryEnumerator Insert:System.Void;System.Int32;System.Object;System.Object RemoveAt:System.Void;System.Int32
System.ComponentModel.IBindingList get_AllowNew:System.Boolean AddNew:System.Object get_AllowEdit:System.Boolean get_AllowRemove:System.Boolean get_SupportsChangeNotification:System.Boolean get_SupportsSearching:System.Boolean get_SupportsSorting:System.Boolean get_IsSorted:System.Boolean get_SortProperty:System.ComponentModel.PropertyDescriptor get_SortDirection:#System.ComponentModel.ListSortDirection add_ListChanged:System.Void;System.ComponentModel.ListChangedEventHandler remove_ListChanged:System.Void;System.ComponentModel.ListChangedEventHandler AddIndex:System.Void;System.ComponentModel.PropertyDescriptor ApplySort:System.Void;System.ComponentModel.PropertyDescriptor;#System.ComponentModel.ListSortDirection Find:System.Int32;System.ComponentModel.PropertyDescriptor;System.Object RemoveIndex:System.Void;System.ComponentModel.PropertyDescriptor RemoveSort:System.Void
System.ComponentModel.IBindingListView ApplySort:System.Void;System.ComponentModel.ListSortDescriptionCollection get_Filter:System.String set_Filter:System.Void;System.String get_SortDescriptions:System.ComponentModel.ListSortDescriptionCollection RemoveFilter:System.Void get_SupportsAdvancedSorting:System.Boolean get_SupportsFiltering:System.Boolean
System.ComponentModel.ICancelAddNew CancelNew:System.Void;System.Int32 EndNew:System.Void;System.Int32
System.ComponentModel.IChangeTracking get_IsChanged:System.Boolean AcceptChanges:System.Void
System.ComponentModel.IComNativeDescriptorHandler GetAttributes:System.ComponentModel.AttributeCollection;System.Object GetClassName:System.String;System.Object GetConverter:System.ComponentModel.TypeConverter;System.Object GetDefaultEvent:System.ComponentModel.EventDescriptor;System.Object GetDefaultProperty:System.ComponentModel.PropertyDescriptor;System.Object GetEditor:System.Object;System.Object;System.Type GetName:System.String;System.Object GetEvents:System.ComponentModel.EventDescriptorCollection;System.Object GetEvents:System.ComponentModel.EventDescriptorCollection;System.Object;System.Attribute[] GetProperties:System.ComponentModel.PropertyDescriptorCollection;System.Object;System.Attribute[] GetPropertyValue:System.Object;System.Object;System.String;&System.Boolean GetPropertyValue:System.Object;System.Object;System.Int32;&System.Boolean
System.ComponentModel.IComponent get_Site:System.ComponentModel.ISite set_Site:System.Void;System.ComponentModel.ISite add_Disposed:System.Void;System.EventHandler remove_Disposed:System.Void;System.EventHandler
System.ComponentModel.IContainer Add:System.Void;System.ComponentModel.IComponent Add:System.Void;System.ComponentModel.IComponent;System.String get_Components:System.ComponentModel.ComponentCollection Remove:System.Void;System.ComponentModel.IComponent
System.ComponentModel.ICustomTypeDescriptor GetAttributes:System.ComponentModel.AttributeCollection GetClassName:System.String GetComponentName:System.String GetConverter:System.ComponentModel.TypeConverter GetDefaultEvent:System.ComponentModel.EventDescriptor GetDefaultProperty:System.ComponentModel.PropertyDescriptor GetEditor:System.Object;System.Type GetEvents:System.ComponentModel.EventDescriptorCollection GetEvents:System.ComponentModel.EventDescriptorCollection;System.Attribute[] GetProperties:System.ComponentModel.PropertyDescriptorCollection GetProperties:System.ComponentModel.PropertyDescriptorCollection;System.Attribute[] GetPropertyOwner:System.Object;System.ComponentModel.PropertyDescriptor
System.ComponentModel.IDataErrorInfo get_Item:System.String;System.String get_Error:System.String
System.ComponentModel.IEditableObject BeginEdit:System.Void EndEdit:System.Void CancelEdit:System.Void
System.ComponentModel.IExtenderProvider CanExtend:System.Boolean;System.Object
System.ComponentModel.IIntellisenseBuilder get_Name:System.String Show:System.Boolean;System.String;System.String;&System.String
System.ComponentModel.IListSource get_ContainsListCollection:System.Boolean GetList:System.Collections.IList
System.ComponentModel.INestedContainer get_Owner:System.ComponentModel.IComponent
System.ComponentModel.INestedSite get_FullName:System.String
System.ComponentModel.INotifyDataErrorInfo get_HasErrors:System.Boolean GetErrors:System.Collections.IEnumerable;System.String add_ErrorsChanged:System.Void;System.EventHandler`1<System.ComponentModel.DataErrorsChangedEventArgs> remove_ErrorsChanged:System.Void;System.EventHandler`1<System.ComponentModel.DataErrorsChangedEventArgs>
System.ComponentModel.INotifyPropertyChanged add_PropertyChanged:System.Void;System.ComponentModel.PropertyChangedEventHandler remove_PropertyChanged:System.Void;System.ComponentModel.PropertyChangedEventHandler
System.ComponentModel.INotifyPropertyChanging add_PropertyChanging:System.Void;System.ComponentModel.PropertyChangingEventHandler remove_PropertyChanging:System.Void;System.ComponentModel.PropertyChangingEventHandler
System.ComponentModel.IRaiseItemChangedEvents get_RaisesItemChangedEvents:System.Boolean
System.ComponentModel.IRevertibleChangeTracking RejectChanges:System.Void
System.ComponentModel.ISite get_Component:System.ComponentModel.IComponent get_Container:System.ComponentModel.IContainer get_DesignMode:System.Boolean get_Name:System.String set_Name:System.Void;System.String
System.ComponentModel.ISupportInitialize BeginInit:System.Void EndInit:System.Void
System.ComponentModel.ISupportInitializeNotification get_IsInitialized:System.Boolean add_Initialized:System.Void;System.EventHandler remove_Initialized:System.Void;System.EventHandler
System.ComponentModel.ISynchronizeInvoke get_InvokeRequired:System.Boolean BeginInvoke:System.IAsyncResult;System.Delegate;System.Object[] EndInvoke:System.Object;System.IAsyncResult Invoke:System.Object;System.Delegate;System.Object[]
System.ComponentModel.ITypeDescriptorContext get_Container:System.ComponentModel.IContainer get_Instance:System.Object get_PropertyDescriptor:System.ComponentModel.PropertyDescriptor OnComponentChanging:System.Boolean OnComponentChanged:System.Void
System.ComponentModel.ITypedList GetListName:System.String;System.ComponentModel.PropertyDescriptor[] GetItemProperties:System.ComponentModel.PropertyDescriptorCollection;System.ComponentModel.PropertyDescriptor[]
System.IAppDomainSetup get_ApplicationBase:System.String set_ApplicationBase:System.Void;System.String get_ApplicationName:System.String set_ApplicationName:System.Void;System.String get_CachePath:System.String set_CachePath:System.Void;System.String get_ConfigurationFile:System.String set_ConfigurationFile:System.Void;System.String get_DynamicBase:System.String set_DynamicBase:System.Void;System.String get_LicenseFile:System.String set_LicenseFile:System.Void;System.String get_PrivateBinPath:System.String set_PrivateBinPath:System.Void;System.String get_PrivateBinPathProbe:System.String set_PrivateBinPathProbe:System.Void;System.String get_ShadowCopyDirectories:System.String set_ShadowCopyDirectories:System.Void;System.String get_ShadowCopyFiles:System.String set_ShadowCopyFiles:System.Void;System.String
System.IAsyncDisposable DisposeAsync:#System.Threading.Tasks.ValueTask
System.IAsyncResult get_IsCompleted:System.Boolean get_AsyncWaitHandle:System.Threading.WaitHandle get_AsyncState:System.Object get_CompletedSynchronously:System.Boolean
System.ICloneable Clone:System.Object
System.IComparable CompareTo:System.Int32;System.Object
System.IComparable`1 CompareTo:System.Int32;!0
System.IConvertible GetTypeCode:#System.TypeCode ToBoolean:System.Boolean;System.IFormatProvider ToChar:System.Char;System.IFormatProvider ToSByte:System.SByte;System.IFormatProvider ToByte:System.Byte;System.IFormatProvider ToInt16:System.Int16;System.IFormatProvider ToUInt16:System.UInt16;System.IFormatProvider ToInt32:System.Int32;System.IFormatProvider ToUInt32:System.UInt32;System.IFormatProvider ToInt64:System.Int64;System.IFormatProvider ToUInt64:System.UInt64;System.IFormatProvider ToSingle:System.Single;System.IFormatProvider ToDouble:System.Double;System.IFormatProvider ToDecimal:#System.Decimal;System.IFormatProvider ToDateTime:#System.DateTime;System.IFormatProvider ToString:System.String;System.IFormatProvider ToType:System.Object;System.Type;System.IFormatProvider
System.ICustomFormatter Format:System.String;System.String;System.Object;System.IFormatProvider
System.IDisposable Dispose:System.Void
System.IEquatable`1 Equals:System.Boolean;!0
System.IFormatProvider GetFormat:System.Object;System.Type
System.IFormattable ToString:System.String;System.String;System.IFormatProvider
System.IObservable`1 Subscribe:System.IDisposable;System.IObserver`1<!0>
System.IObserver`1 OnNext:System.Void;!0 OnError:System.Void;System.Exception OnCompleted:System.Void
System.IProgress`1 Report:System.Void;!0
System.IServiceProvider GetService:System.Object;System.Type
System.Linq.IGrouping`2 get_Key:!0
System.Linq.ILookup`2 get_Count:System.Int32 get_Item:System.Collections.Generic.IEnumerable`1<!1>;!0 Contains:System.Boolean;!0
System.Linq.IQueryable get_Expression:System.Linq.Expressions.Expression get_ElementType:System.Type get_Provider:System.Linq.IQueryProvider
System.Reflection.ICustomAttributeProvider GetCustomAttributes:System.Object[];System.Boolean GetCustomAttributes:System.Object[];System.Type;System.Boolean IsDefined:System.Boolean;System.Type;System.Boolean
System.Reflection.IReflect GetMethod:System.Reflection.MethodInfo;System.String;#System.Reflection.BindingFlags;System.Reflection.Binder;System.Type[];#System.Reflection.ParameterModifier[] GetMethod:System.Reflection.MethodInfo;System.String;#System.Reflection.BindingFlags GetMethods:System.Reflection.MethodInfo[];#System.Reflection.BindingFlags GetField:System.Reflection.FieldInfo;System.String;#System.Reflection.BindingFlags GetFields:System.Reflection.FieldInfo[];#System.Reflection.BindingFlags GetProperty:System.Reflection.PropertyInfo;System.String;#System.Reflection.BindingFlags GetProperty:System.Reflection.PropertyInfo;System.String;#System.Reflection.BindingFlags;System.Reflection.Binder;System.Type;System.Type[];#System.Reflection.ParameterModifier[] GetProperties:System.Reflection.PropertyInfo[];#System.Reflection.BindingFlags GetMember:System.Reflection.MemberInfo[];System.String;#System.Reflection.BindingFlags GetMembers:System.Reflection.MemberInfo[];#System.Reflection.BindingFlags InvokeMember:System.Object;System.String;#System.Reflection.BindingFlags;System.Reflection.Binder;System.Object;System.Object[];#System.Reflection.ParameterModifier[];System.Globalization.CultureInfo;System.String[] get_UnderlyingSystemType:System.Type
System.Reflection.IReflectableType GetTypeInfo:System.Reflection.TypeInfo
System.Runtime.CompilerServices.IAsyncStateMachine MoveNext:System.Void SetStateMachine:System.Void;System.Runtime.CompilerServices.IAsyncStateMachine
System.Runtime.CompilerServices.ICriticalNotifyCompletion UnsafeOnCompleted:System.Void;System.Action
System.Runtime.CompilerServices.INotifyCompletion OnCompleted:System.Void;System.Action
System.Runtime.CompilerServices.IRuntimeVariables get_Count:System.Int32 get_Item:System.Object;System.Int32 set_Item:System.Void;System.Int32;System.Object
System.Runtime.CompilerServices.IStrongBox get_Value:System.Object set_Value:System.Void;System.Object
System.Runtime.CompilerServices.ITuple get_Length:System.Int32 get_Item:System.Object;System.Int32
System.Runtime.Serialization.IDeserializationCallback OnDeserialization:System.Void;System.Object
System.Runtime.Serialization.IFormatter Deserialize:System.Object;System.IO.Stream Serialize:System.Void;System.IO.Stream;System.Object get_SurrogateSelector:System.Runtime.Serialization.ISurrogateSelector set_SurrogateSelector:System.Void;System.Runtime.Serialization.ISurrogateSelector get_Binder:System.Runtime.Serialization.SerializationBinder set_Binder:System.Void;System.Runtime.Serialization.SerializationBinder get_Context:#System.Runtime.Serialization.StreamingContext set_Context:System.Void;#System.Runtime.Serialization.StreamingContext
System.Runtime.Serialization.IFormatterConverter Convert:System.Object;System.Object;System.Type Convert:System.Object;System.Object;#System.TypeCode ToBoolean:System.Boolean;System.Object ToChar:System.Char;System.Object ToSByte:System.SByte;System.Object ToByte:System.Byte;System.Object ToInt16:System.Int16;System.Object ToUInt16:System.UInt16;System.Object ToInt32:System.Int32;System.Object ToUInt32:System.UInt32;System.Object ToInt64:System.Int64;System.Object ToUInt64:System.UInt64;System.Object ToSingle:System.Single;System.Object ToDouble:System.Double;System.Object ToDecimal:#System.Decimal;System.Object ToDateTime:#System.DateTime;System.Object ToString:System.String;System.Object
System.Runtime.Serialization.IObjectReference GetRealObject:System.Object;#System.Runtime.Serialization.StreamingContext
System.Runtime.Serialization.ISafeSerializationData CompleteDeserialization:System.Void;System.Object
System.Runtime.Serialization.ISerializable GetObjectData:System.Void;System.Runtime.Serialization.SerializationInfo;#System.Runtime.Serialization.StreamingContext
System.Runtime.Serialization.ISerializationSurrogate GetObjectData:System.Void;System.Object;System.Runtime.Serialization.SerializationInfo;#System.Runtime.Serialization.StreamingContext SetObjectData:System.Object;System.Object;System.Runtime.Serialization.SerializationInfo;#System.Runtime.Serialization.StreamingContext;System.Runtime.Serialization.ISurrogateSelector
System.Runtime.Serialization.ISurrogateSelector ChainSelector:System.Void;System.Runtime.Serialization.ISurrogateSelector GetSurrogate:System.Runtime.Serialization.ISerializationSurrogate;System.Type;#System.Runtime.Serialization.StreamingContext;&System.Runtime.Serialization.ISurrogateSelector GetNextSelector:System.Runtime.Serialization.ISurrogateSelector
System.Threading.Tasks.Sources.IValueTaskSource GetStatus:#System.Threading.Tasks.Sources.ValueTaskSourceStatus;System.Int16 OnCompleted:System.Void;System.Action`1<System.Object>;System.Object;System.Int16;#System.Threading.Tasks.Sources.ValueTaskSourceOnCompletedFlags GetResult:System.Void;System.Int16
System.Threading.Tasks.Sources.IValueTaskSource`1 GetStatus:#System.Threading.Tasks.Sources.ValueTaskSourceStatus;System.Int16 OnCompleted:System.Void;System.Action`1<System.Object>;System.Object;System.Int16;#System.Threading.Tasks.Sources.ValueTaskSourceOnCompletedFlags GetResult:!0;System.Int16""".split('\n')}
# the interfaces that each of them brings along
PARENTS = {row.split(' ', 1)[0]: row.split(' ')[1:] for row in """\
System.Buffers.IMemoryOwner`1 System.IDisposable
System.Collections.Concurrent.IProducerConsumerCollection`1 System.Collections.ICollection System.Collections.Generic.IEnumerable`1<!0> System.Collections.IEnumerable
System.Collections.Generic.IAsyncEnumerator`1 System.IAsyncDisposable
System.Collections.Generic.ICollection`1 System.Collections.Generic.IEnumerable`1<!0> System.Collections.IEnumerable
System.Collections.Generic.IDictionary`2 System.Collections.Generic.IEnumerable`1<#System.Collections.Generic.KeyValuePair`2<!0,!1>> System.Collections.IEnumerable System.Collections.Generic.ICollection`1<#System.Collections.Generic.KeyValuePair`2<!0,!1>>
System.Collections.Generic.IEnumerable`1 System.Collections.IEnumerable
System.Collections.Generic.IEnumerator`1 System.Collections.IEnumerator System.IDisposable
System.Collections.Generic.IList`1 System.Collections.Generic.IEnumerable`1<!0> System.Collections.IEnumerable System.Collections.Generic.ICollection`1<!0>
System.Collections.Generic.IReadOnlyCollection`1 System.Collections.Generic.IEnumerable`1<!0> System.Collections.IEnumerable
System.Collections.Generic.IReadOnlyDictionary`2 System.Collections.Generic.IEnumerable`1<#System.Collections.Generic.KeyValuePair`2<!0,!1>> System.Collections.IEnumerable System.Collections.Generic.IReadOnlyCollection`1<#System.Collections.Generic.KeyValuePair`2<!0,!1>>
System.Collections.Generic.IReadOnlyList`1 System.Collections.Generic.IEnumerable`1<!0> System.Collections.IEnumerable System.Collections.Generic.IReadOnlyCollection`1<!0>
System.Collections.Generic.ISet`1 System.Collections.Generic.IEnumerable`1<!0> System.Collections.IEnumerable System.Collections.Generic.ICollection`1<!0>
System.Collections.ICollection System.Collections.IEnumerable
System.Collections.IDictionary System.Collections.ICollection System.Collections.IEnumerable
System.Collections.IDictionaryEnumerator System.Collections.IEnumerator
System.Collections.IList System.Collections.ICollection System.Collections.IEnumerable
System.Collections.Specialized.IOrderedDictionary System.Collections.ICollection System.Collections.IDictionary System.Collections.IEnumerable
System.ComponentModel.IBindingList System.Collections.ICollection System.Collections.IEnumerable System.Collections.IList
System.ComponentModel.IBindingListView System.Collections.ICollection System.Collections.IEnumerable System.Collections.IList System.ComponentModel.IBindingList
System.ComponentModel.IComponent System.IDisposable
System.ComponentModel.IContainer System.IDisposable
System.ComponentModel.INestedContainer System.ComponentModel.IContainer System.IDisposable
System.ComponentModel.INestedSite System.IServiceProvider System.ComponentModel.ISite
System.ComponentModel.IRevertibleChangeTracking System.ComponentModel.IChangeTracking
System.ComponentModel.ISite System.IServiceProvider
System.ComponentModel.ISupportInitializeNotification System.ComponentModel.ISupportInitialize
System.ComponentModel.ITypeDescriptorContext System.IServiceProvider
System.Linq.IGrouping`2 System.Collections.Generic.IEnumerable`1<!1> System.Collections.IEnumerable
System.Linq.ILookup`2 System.Collections.Generic.IEnumerable`1<System.Linq.IGrouping`2<!0,!1>> System.Collections.IEnumerable
System.Linq.IOrderedEnumerable`1 System.Collections.Generic.IEnumerable`1<!0> System.Collections.IEnumerable
System.Linq.IOrderedQueryable System.Linq.IQueryable System.Collections.IEnumerable
System.Linq.IQueryable System.Collections.IEnumerable
System.Linq.IQueryable`1 System.Linq.IQueryable System.Collections.Generic.IEnumerable`1<!0> System.Collections.IEnumerable
System.Resources.IResourceReader System.Collections.IEnumerable System.IDisposable
System.Resources.IResourceWriter System.IDisposable
System.Runtime.CompilerServices.ICriticalNotifyCompletion System.Runtime.CompilerServices.INotifyCompletion""".split('\n')}
